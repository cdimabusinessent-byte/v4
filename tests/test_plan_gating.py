"""M2: plan and quota gates refuse with stable codes."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantEntitlement
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.entitlements import consume_quota, require_feature, require_write_allowed
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

EMAIL = "gating@example.com"
PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session) -> str:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=EMAIL, password=PASSWORD, display_name="gating", device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    return user.tenant_id


def signed_in_client(db: Session) -> tuple[TestClient, dict[str, str], str]:
    tenant_id = register(db)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=EMAIL, password=PASSWORD)
    )
    return client, {"Authorization": f"Bearer {login['session']['token']}"}, tenant_id


def close(client: TestClient, db: Session) -> None:
    client.__exit__(None, None, None)
    db.close()


def test_free_plan_refuses_portfolio_backtest_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.post(
            "/api/backtest/portfolio",
            json={"symbols": ["EURUSD", "GBPUSD"], "history_limit": 200, "initial_balance": 1000},
            headers=headers,
        )
        assert response.status_code == 402, response.text
        body = response.json()
        assert body["code"] == "PLAN_REQUIRED"
        assert body["feature"] == "research.portfolio"
        assert body["required_plans"] == ["TRADER", "DESK", "ENTERPRISE"]
        assert body["required_plan_names"] == ["Trader", "Desk", "Enterprise"]
        assert body["feature_label"] == "Portfolio and batch backtests"
    finally:
        close(client, db)


def test_free_plan_refuses_csv_export_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.get("/api/ui/export/executions.csv", headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["feature"] == "data.export"
    finally:
        close(client, db)


def test_free_plan_refuses_automation_command_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.post(
            "/api/tenant/commands",
            json={"command_type": "SET_AUTOMATION", "enabled": True},
            headers=headers,
        )
        assert response.status_code == 402, response.text
        assert response.json()["feature"] == "exec.auto"
    finally:
        close(client, db)


def test_paid_plan_passes_the_portfolio_gate() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        apply_plan(db, tenant_id, "TRADER")
        db.commit()
        response = client.post(
            "/api/backtest/portfolio",
            json={"symbols": ["EURUSD"], "history_limit": 200, "initial_balance": 1000},
            headers=headers,
        )
        # The plan no longer blocks it; a missing market-data path may still
        # return 400, which is not a plan refusal.
        assert response.status_code != 402, response.text
    finally:
        close(client, db)


def test_quota_refuses_with_429_and_a_reset_time() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        entitlement = db.get(TenantEntitlement, tenant_id)
        assert entitlement is not None
        limits = json.loads(entitlement.limits_json)
        limits["research_runs_per_month"] = 1
        entitlement.limits_json = json.dumps(limits)
        db.add(entitlement)
        db.commit()

        consume_quota(db, TenantScope(tenant_id=tenant_id), "research_runs_per_month")
        db.commit()

        response = client.post(
            "/api/backtest/run", params={"history_limit": 200}, headers=headers
        )
        assert response.status_code == 429, response.text
        body = response.json()
        assert body["code"] == "QUOTA_EXCEEDED"
        assert body["metric"] == "research_runs_per_month"
        assert body["metric_label"] == "Research runs per month"
        assert body["limit"] == 1
        assert body["used"] == 1
        assert response.headers["Retry-After"]
        assert body["resets_at"]
    finally:
        close(client, db)


def test_read_only_membership_refuses_writes_and_keeps_reads() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        entitlement = db.get(TenantEntitlement, tenant_id)
        assert entitlement is not None
        entitlement.status = "READ_ONLY"
        db.add(entitlement)
        db.commit()

        refused = client.post("/api/backtest/run", params={"history_limit": 200}, headers=headers)
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "SUBSCRIPTION_INACTIVE"

        read = client.get("/api/billing/plan", headers=headers)
        assert read.status_code == 200, read.text
    finally:
        close(client, db)


def test_emergency_halt_is_never_gated() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        entitlement = db.get(TenantEntitlement, tenant_id)
        assert entitlement is not None
        entitlement.status = "READ_ONLY"
        db.add(entitlement)
        db.commit()

        response = client.post(
            "/api/tenant/commands",
            json={"command_type": "EMERGENCY_HALT", "enabled": True, "reason": "risk review"},
            headers=headers,
        )
        assert response.status_code not in (402, 403), response.text
    finally:
        close(client, db)


def test_gate_helpers_raise_for_a_locked_feature() -> None:
    db, _ = make_db()
    tenant_id = register(db)
    scope = TenantScope(tenant_id=tenant_id)
    try:
        require_feature(db, scope, "exec.paper")
        try:
            require_feature(db, scope, "exec.live")
        except PermissionError as exc:
            assert getattr(exc, "feature", None) == "exec.live"
        else:  # pragma: no cover - the test fails loudly if the gate is open
            raise AssertionError("exec.live must be refused on the free plan")

        entitlement = db.get(TenantEntitlement, tenant_id)
        assert entitlement is not None
        entitlement.status = "SUSPENDED"
        db.add(entitlement)
        db.commit()
        try:
            require_write_allowed(db, scope)
        except PermissionError:
            pass
        else:  # pragma: no cover
            raise AssertionError("a suspended membership must refuse a write")
    finally:
        db.close()


def test_free_plan_refuses_ops_evidence_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.get("/api/operations/plan-features/ops-evidence", headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["feature"] == "ops.evidence"
    finally:
        close(client, db)


def test_free_plan_refuses_support_priority_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.get("/api/operations/plan-features/support-priority", headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["feature"] == "support.priority"
    finally:
        close(client, db)


def test_free_plan_refuses_branding_with_402() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in_client(db)
    try:
        response = client.get("/api/operations/plan-features/branding", headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["feature"] == "branding"
    finally:
        close(client, db)


def test_desk_plan_passes_ops_evidence_and_support_priority() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        apply_plan(db, tenant_id, "DESK")
        db.commit()
        for path in ("/api/operations/plan-features/ops-evidence", "/api/operations/plan-features/support-priority"):
            response = client.get(path, headers=headers)
            assert response.status_code != 402, response.text
    finally:
        close(client, db)


def test_enterprise_plan_passes_branding() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in_client(db)
    try:
        apply_plan(db, tenant_id, "ENTERPRISE")
        db.commit()
        response = client.get("/api/operations/plan-features/branding", headers=headers)
        assert response.status_code != 402, response.text
    finally:
        close(client, db)
