from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AccountRiskLedger,
    AppUser,
    Base,
    MobileSession,
    Mt5Profile,
    Tenant,
    TenantAuditEvent,
    TenantEntitlement,
    TenantMembership,
    TenantPrivacyRequest,
    Trade,
)
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.privacy import PrivacyService
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(auth: MobileAuthService, db: Session, email: str) -> dict:
    return auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password="correct-horse-battery-staple",
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )


def _grant_plan(db: Session, tenant_id: str, code: str = "DESK") -> None:
    """Give the tenant a plan that includes the feature under test."""
    import json

    from app.services.plans import PLAN_CATALOG

    spec = PLAN_CATALOG[code]
    row = db.get(TenantEntitlement, tenant_id)
    if row is None:
        row = TenantEntitlement(tenant_id=tenant_id)
        db.add(row)
    row.plan_code = spec.code
    row.max_profiles = int(spec.limits["max_profiles"])
    row.max_active_workers = int(spec.limits["max_active_workers"])
    row.live_execution_allowed = "exec.live" in spec.features
    row.features_json = json.dumps(list(spec.features))
    row.limits_json = json.dumps(dict(spec.limits))
    row.status = "ACTIVE"
    row.source = "MANUAL_GRANT"
    db.commit()


def _two_tenants(db: Session) -> tuple[TenantScope, TenantScope, dict, dict]:
    auth = MobileAuthService()
    a = register(auth, db, "alice@example.com")
    b = register(auth, db, "bob@example.com")
    scope_a = auth.get_session_context(db, a["session"]["token"])["principal"].scope
    scope_b = auth.get_session_context(db, b["session"]["token"])["principal"].scope
    return scope_a, scope_b, a, b


def _seed_tenant_data(db: Session, scope: TenantScope, *, label: str) -> None:
    set_database_tenant(db, scope.tenant_id)
    db.add(
        Trade(
            tenant_id=scope.tenant_id,
            symbol="EURUSD",
            side="BUY",
            quantity=0.1,
            price=1.1,
            quote_amount=11.0,
            rsi_value=50.0,
            signal="BUY",
            status="FILLED",
            notes=label,
        )
    )
    db.add(
        Mt5Profile(
            tenant_id=scope.tenant_id,
            owner_id=scope.tenant_id,
            label=label,
            login=1001,
            password_encrypted="must-not-export",
            server="Broker-Demo",
            symbols_csv="EURUSD",
            volume_lots=0.01,
            is_active=True,
        )
    )
    db.commit()


# --- P3.1 Privacy export / delete -------------------------------------------


def test_privacy_export_contains_only_own_tenant_and_no_secrets() -> None:
    db, _ = make_db()
    scope_a, scope_b, a, _ = _two_tenants(db)
    _seed_tenant_data(db, scope_a, label="alice-only")
    _seed_tenant_data(db, scope_b, label="bob-only")

    item = TenantPrivacyRequest(
        tenant_id=scope_a.tenant_id,
        requested_by_user_id=scope_a.actor_user_id or 0,
        request_type="EXPORT",
        status="PENDING",
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    service = PrivacyService()
    state = service.process_request(db, item.id, scope_a)
    assert state["status"] == "COMPLETED"
    assert state["artifact_reference"]

    # The row for tenant B cannot be processed under tenant A's scope.
    other = TenantPrivacyRequest(
        tenant_id=scope_b.tenant_id,
        requested_by_user_id=scope_b.actor_user_id or 0,
        request_type="EXPORT",
        status="PENDING",
    )
    db.add(other)
    db.commit()
    db.refresh(other)
    with pytest.raises(ValueError, match="not found"):
        service.process_request(db, other.id, scope_a)

    # Re-processing a completed request is a no-op.
    again = service.process_request(db, item.id, scope_a)
    assert again["status"] == "COMPLETED"
    assert again["artifact_reference"] == state["artifact_reference"]

    # The archive itself: save it to a scratch dir and read it back.
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        svc = PrivacyService(export_dir=Path(tmp))
        item2 = TenantPrivacyRequest(
            tenant_id=scope_a.tenant_id,
            requested_by_user_id=scope_a.actor_user_id or 0,
            request_type="EXPORT",
            status="PENDING",
        )
        db.add(item2)
        db.commit()
        db.refresh(item2)
        result = svc.process_request(db, item2.id, scope_a)
        assert result["status"] == "COMPLETED"
        filename = result["artifact_reference"].split(":")[1]
        payload = (Path(tmp) / filename).read_bytes().decode()
        assert "alice-only" in payload
        assert "bob-only" not in payload
        assert "must-not-export" not in payload
        assert "password_encrypted" not in payload
    db.close()


def test_privacy_delete_removes_tenant_data_and_closes_users() -> None:
    db, _ = make_db()
    auth = MobileAuthService()
    scope_a, scope_b, a, _ = _two_tenants(db)
    _seed_tenant_data(db, scope_a, label="alice-data")
    _seed_tenant_data(db, scope_b, label="bob-data")
    record_tenant_audit(
        db, scope_a, action="TEST_EVENT", resource_type="NOTE",
        details={"secret_note": "do-not-keep"},
    )

    item = TenantPrivacyRequest(
        tenant_id=scope_a.tenant_id,
        requested_by_user_id=scope_a.actor_user_id or 0,
        request_type="DELETE",
        status="PENDING",
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    service = PrivacyService()
    state = service.process_request(db, item.id, scope_a)
    assert state["status"] == "COMPLETED"

    set_database_tenant(db, scope_a.tenant_id)
    assert db.scalar(select(Trade).where(Trade.tenant_id == scope_a.tenant_id)) is None
    assert db.scalar(select(Mt5Profile).where(Mt5Profile.tenant_id == scope_a.tenant_id)) is None
    user = db.scalar(select(AppUser).where(AppUser.tenant_id == scope_a.tenant_id))
    assert user is not None
    assert user.is_active is False
    assert user.email != "alice@example.com"
    tenant = db.get(Tenant, scope_a.tenant_id)
    assert tenant is not None
    assert tenant.status == "DELETED"
    audit = db.scalars(select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == scope_a.tenant_id)).all()
    # The pre-delete event's free text is emptied. Only the deletion's own
    # completion event may carry detail, and it carries no customer text.
    for row in audit:
        if row.action == "TEST_EVENT":
            assert row.details_json == "{}"
    assert all("do-not-keep" not in row.details_json for row in audit)
    memberships = db.scalars(select(TenantMembership).where(TenantMembership.tenant_id == scope_a.tenant_id)).all()
    assert memberships == []
    sessions = db.scalars(select(MobileSession).where(MobileSession.tenant_id == scope_a.tenant_id)).all()
    assert sessions == []

    # Tenant B is untouched.
    set_database_tenant(db, scope_b.tenant_id)
    assert db.scalar(select(Trade).where(Trade.tenant_id == scope_b.tenant_id)) is not None
    user_b = db.scalar(select(AppUser).where(AppUser.tenant_id == scope_b.tenant_id))
    assert user_b is not None and user_b.is_active is True
    db.close()


# --- P3.2 Entitlements ------------------------------------------------------


def test_profile_quota_blocks_creation_at_limit() -> None:
    from cryptography.fernet import Fernet

    from app.schemas import Mt5ProfileCreateRequest
    from app.services.mt5_profiles import Mt5ProfileService

    db, _ = make_db()
    scope_a, _, _, _ = _two_tenants(db)
    entitlement = db.get(TenantEntitlement, scope_a.tenant_id)
    assert entitlement is not None
    entitlement.max_profiles = 1
    db.add(entitlement)
    db.commit()

    service = Mt5ProfileService(
        Settings(database_url="sqlite:///:memory:", mt5_profile_encryption_key=Fernet.generate_key().decode())
    )
    payload = Mt5ProfileCreateRequest(
        label="P1", login=1001, password="broker-secret", server="Broker-Demo",
        primary_symbol="EURUSD", symbols=["EURUSD"], volume_lots=0.01,
    )
    service.create_profile(db, payload, scope_a)
    with pytest.raises(ValueError, match="quota"):
        service.create_profile(db, payload.model_copy(update={"label": "P2"}), scope_a)
    db.close()


def test_live_execution_blocked_at_submission_when_plan_disallows_it() -> None:
    import asyncio
    from decimal import Decimal

    from app.config import Settings as AppSettings
    from app.services.mt5_execution import Mt5ExecutionService

    db, _ = make_db()
    scope_a, _, _, _ = _two_tenants(db)
    _seed_tenant_data(db, scope_a, label="alice-data")

    settings = AppSettings(
        database_url="sqlite:///:memory:", execution_provider="mt5",
        mt5_execution_mode="queue", mt5_runtime_owner_id=scope_a.tenant_id,
        saas_worker_lease_seconds=60,
    )

    class FakeClient:
        def __init__(self, settings):
            self.settings = settings

        async def place_market_buy(self, symbol, volume, **kwargs):
            return {"order": 1, "price": 1.1, "volume": float(volume)}

        async def get_symbol_market_state(self, symbol):
            return {"bid": 1.1, "ask": 1.1002}

    from app.services.mt5_workers import Mt5WorkerLeaseService

    leases = Mt5WorkerLeaseService(60)
    profile = db.scalar(select(Mt5Profile).where(Mt5Profile.tenant_id == scope_a.tenant_id))
    lease = leases.acquire(db, scope_a, profile.id, "p3-worker")
    execution = Mt5ExecutionService(settings, mt5_client_factory=FakeClient, worker_lease_service=leases)
    # Queueing works. Submission is where a disallowed plan stops the order.
    queued = execution._queue_job(
        db, owner_id=scope_a.tenant_id, signal_symbol="EURUSD",
        execution_symbol="EURUSD", action="BUY", volume=Decimal("0.01"),
        stop_loss=None, take_profit=None, client_order_id="p3-live-1",
        execution_request_id=None,
    )
    assert queued["status"] == "QUEUED"
    result = asyncio.run(execution.process_next_job(
        db, runtime_settings=settings, scope=scope_a, profile_id=profile.id,
        worker_id="p3-worker", fencing_token=lease.fencing_token,
    ))
    assert result is not None and result["status"] == "FAILED"
    assert "live execution" in result["error"]
    # Closing a position stays allowed.
    queued_close = execution._queue_job(
        db, owner_id=scope_a.tenant_id, signal_symbol="EURUSD",
        execution_symbol="EURUSD", action="CLOSE_LONG", volume=Decimal("0.01"),
        stop_loss=None, take_profit=None, client_order_id="p3-close-1",
        execution_request_id=None, position_ticket=123,
    )
    assert queued_close["status"] == "QUEUED"
    db.close()


# --- P3.3 Password reset / sessions / audit ---------------------------------


def test_password_reset_revokes_sessions_and_is_single_use() -> None:
    db, _ = make_db()
    auth = MobileAuthService()
    first = register(auth, db, "reset@example.com")
    token1 = first["session"]["token"]

    raw = auth.create_password_reset_token(db, "reset@example.com")
    assert raw
    assert auth.reset_password(db, raw, "a-brand-new-password") is True

    # Old session is dead.
    with pytest.raises(ValueError):
        auth.get_session_context(db, token1)
    # New password works, old one does not.
    from app.schemas import MobileAuthLoginRequest

    assert auth.login_user(db, MobileAuthLoginRequest(email="reset@example.com", password="a-brand-new-password"))
    # Token cannot be used twice.
    with pytest.raises(ValueError, match="already used|invalid"):
        auth.reset_password(db, raw, "another-password-1")
    # Unknown email yields no token.
    assert auth.create_password_reset_token(db, "nobody@example.com") is None
    db.close()


def test_audit_search_filters_and_pages() -> None:
    db, _ = make_db()
    scope_a, scope_b, _, _ = _two_tenants(db)
    record_tenant_audit(db, scope_a, action="ALPHA_ONE", resource_type="NOTE", result="SUCCESS")
    record_tenant_audit(db, scope_a, action="ALPHA_TWO", resource_type="NOTE", result="FAILURE")
    record_tenant_audit(db, scope_b, action="ALPHA_ONE", resource_type="NOTE", result="SUCCESS")
    _grant_plan(db, scope_a.tenant_id)

    settings = Settings(database_url="sqlite:///:memory:", saas_cookie_secure=False)
    app = create_app()
    factory_holder = {}

    def _db_override():
        yield db

    app.dependency_overrides[get_db] = _db_override
    with TestClient(app) as client:
        app.state.mobile_auth_service = MobileAuthService()
        # Log in through the service to get a real session token.
        auth = app.state.mobile_auth_service
        # Reuse the users created above by logging in with their passwords.
        login = auth.login_user(
            db,
            __import__("app.schemas", fromlist=["MobileAuthLoginRequest"]).MobileAuthLoginRequest(
                email="alice@example.com", password="correct-horse-battery-staple"
            ),
        )
        token = login["session"]["token"]
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.get("/api/me/audit", headers=headers, params={"action": "ALPHA_ONE"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["items"]
        assert all(item["action"] == "ALPHA_ONE" for item in body["items"])
        resp2 = client.get("/api/me/audit", headers=headers, params={"result": "FAILURE"})
        assert resp2.status_code == 200
        assert all(item["result"] == "FAILURE" for item in resp2.json()["items"])
        resp3 = client.get("/api/me/audit/export", headers=headers)
        assert resp3.status_code == 200
        assert "details_json" not in str(resp3.json())
    db.close()


# --- P3.4 Invite registration / config ---------------------------------------


def test_invite_required_registration() -> None:
    db, _ = make_db()
    auth = MobileAuthService()
    code = auth.create_registration_invite(db)
    payload = MobileAuthRegisterRequest(
        email="invited@example.com", password="correct-horse-battery-staple", display_name="invited"
    )
    with pytest.raises(ValueError, match="invite"):
        auth.register_user(db, payload, invite_required=True)
    result = auth.register_user(db, payload, invite_code=code, invite_required=True)
    assert result["user"]["email"] == "invited@example.com"
    # The code is spent.
    payload2 = MobileAuthRegisterRequest(
        email="second@example.com", password="correct-horse-battery-staple", display_name="second"
    )
    with pytest.raises(ValueError, match="invite"):
        auth.register_user(db, payload2, invite_code=code, invite_required=True)
    db.close()


def test_registration_disabled_by_default_and_production_config_guards() -> None:
    db, _ = make_db()
    settings = Settings(database_url="sqlite:///:memory:")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    auth = MobileAuthService()
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        app.state.settings = settings
        resp = client.post(
            "/api/auth/register",
            json={"email": "blocked@example.com", "password": "correct-horse-battery-staple"},
        )
        assert resp.status_code == 403

    # Production refuses the development CSRF key.
    prod = Settings(
        environment="production",
        database_url="postgresql+psycopg://u:p@host:5432/db",
        saas_auth_required=True,
        saas_cookie_secure=True,
        saas_csrf_signing_key="development-only-beacon-csrf-key",
        mt5_execution_mode="queue",
        legacy_control_api_enabled=False,
    )
    with pytest.raises(ValueError, match="development CSRF"):
        prod.validate_saas_configuration()
    db.close()
