"""M3: the plan badge, locked panels, pricing page and billing page."""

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
from app.services.plans import PLAN_CATALOG

EMAIL = "plans-ui@example.com"
PASSWORD = "correct-horse-battery-staple"
TENANT = "UI Workspaces"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def set_plan(db: Session, tenant_id: str, code: str) -> None:
    spec = PLAN_CATALOG[code]
    row = db.get(TenantEntitlement, tenant_id)
    assert row is not None
    row.plan_code = spec.code
    row.max_profiles = int(spec.limits["max_profiles"])
    row.max_active_workers = int(spec.limits["max_active_workers"])
    row.live_execution_allowed = "exec.live" in spec.features
    row.features_json = json.dumps(list(spec.features))
    row.limits_json = json.dumps(dict(spec.limits))
    row.status = "ACTIVE"
    row.source = "PLAN"
    db.add(row)
    db.commit()


def signed_in(db: Session) -> tuple[TestClient, dict[str, str], str]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=EMAIL, password=PASSWORD, display_name=TENANT, device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=EMAIL, password=PASSWORD)
    )
    return client, {"Authorization": f"Bearer {login['session']['token']}"}, user.tenant_id


def test_pricing_page_is_public_and_lists_every_plan() -> None:
    db, _ = make_db()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    try:
        with TestClient(app) as client:
            page = client.get("/pricing")
            assert page.status_code == 200, page.text
            for spec in PLAN_CATALOG.values():
                assert spec.name in page.text
            assert "$49" in page.text
            assert "Live broker execution" in page.text
            # Marketing look: the page shell now matches the marketing site.
            # The old app-shell style sheets must stay off this page.
            assert 'class="site"' in page.text, "pricing must use the marketing page shell"
            assert "marketing.css" in page.text
            assert "tokens.css" not in page.text and "base.css" not in page.text and "components.css" not in page.text and "pages.css" not in page.text, "old app-shell styles must not load on /pricing"
            assert 'class="site-header"' in page.text and 'class="site-footer"' in page.text
            assert "Choose Your Trading Environment." in page.text
            assert 'class="price-grid"' in page.text and 'class="price-table"' in page.text
            assert 'href="/login"' in page.text, "every plan button must still go to the backend sign-in"
            assert page.text.count('href="/login"') >= 5
            assert 'href="/#platform"' in page.text and 'href="/#research"' in page.text, "header section links must point at the home page so they work from /pricing"
            assert 'href="/#features"' not in page.text, "the cut platform section must not be linked"
    finally:
        db.close()


def test_plan_badge_shows_the_tenant_plan() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in(db)
    try:
        free = client.get("/", headers=headers)
        assert free.status_code == 200, free.text
        assert 'class="plan-badge' in free.text
        assert "Paper" in free.text

        set_plan(db, tenant_id, "DESK")
        paid = client.get("/", headers=headers)
        assert paid.status_code == 200, paid.text
        assert "Desk" in paid.text
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_billing_page_reads_the_plan_endpoint_shape() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in(db)
    try:
        page = client.get("/ui/billing", headers=headers)
        assert page.status_code == 200, page.text
        assert "Plan and usage" in page.text
        assert "Paper" in page.text
        assert "Research runs this month" in page.text
        assert "research.backtest" in page.text

        api = client.get("/api/billing/plan", headers=headers)
        assert api.status_code == 200
        assert api.json()["tenant_id"] == tenant_id
        assert api.json()["plan"]["code"] == "PAPER"
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_plan_refusal_payload_gives_the_page_labels_for_the_locked_panel() -> None:
    db, _ = make_db()
    client, headers, _ = signed_in(db)
    try:
        refused = client.post(
            "/api/backtest/portfolio",
            json={"symbols": ["EURUSD", "GBPUSD"], "history_limit": 200, "initial_balance": 1000},
            headers=headers,
        )
        assert refused.status_code == 402, refused.text
        body = refused.json()
        assert body["feature_label"] == "Portfolio and batch backtests"
        assert body["required_plan_names"] == ["Trader", "Desk", "Enterprise"]
        assert body["message"]

        asset = client.get("/static/js/plan-error.js")
        assert asset.status_code == 200, asset.text
        assert "locked-panel" in asset.text
        page = client.get("/", headers=headers)
        assert "/static/js/plan-error.js" in page.text
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_free_plan_sees_locked_panels_that_name_the_plan() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in(db)
    try:
        research = client.get("/ui/research-lab", headers=headers)
        assert research.status_code == 200, research.text
        assert "locked-panel" in research.text
        assert "Included from Trader" in research.text
        assert "/api/ui/export/experiments.csv" not in research.text

        positions = client.get("/ui/positions-execution", headers=headers)
        assert "Journal export" in positions.text

        admin = client.get("/ui/administration", headers=headers)
        assert admin.status_code == 200
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_paid_plan_hides_the_lock_and_shows_the_export_link() -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_in(db)
    try:
        set_plan(db, tenant_id, "DESK")
        research = client.get("/ui/research-lab", headers=headers)
        assert research.status_code == 200, research.text
        assert "Portfolio and batch backtests</h3>" not in research.text
        assert "/api/ui/export/experiments.csv" in research.text

        positions = client.get("/ui/positions-execution", headers=headers)
        assert "/api/ui/export/executions.csv" in positions.text
    finally:
        client.__exit__(None, None, None)
        db.close()
