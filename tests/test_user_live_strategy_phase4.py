"""User live strategy Phase 4: API endpoints and strategy page UI."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import require_csrf, require_current_principal
from app.config import get_settings
from app.database import get_db
from app.main import app as shared_app, create_app, get_mt5_profile_service, get_strategy_config_service
from app.models import (
    Base,
    Mt5Profile,
    StrategyConfig,
    Tenant,
    TenantAuditEvent,
    TenantEntitlement,
    Trade,
)
from app.services.mt5_profiles import Mt5ProfileService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import MT5_TRADE_MODE_REAL, CurrentPrincipal, TenantScope
from cryptography.fernet import Fernet

TENANT_ID = "live-phase4"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Tenant(id=TENANT_ID, name="Live Phase 4", status="ACTIVE"))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def scope() -> TenantScope:
    return TenantScope(tenant_id=TENANT_ID, actor_user_id=1, role="OWNER")


@pytest.fixture()
def config_service() -> StrategyConfigService:
    return StrategyConfigService(get_settings())


@pytest.fixture()
def profile_service() -> Mt5ProfileService:
    settings = get_settings().model_copy(
        update={"mt5_profile_encryption_key": Fernet.generate_key().decode("utf-8")}
    )
    return Mt5ProfileService(settings)


@pytest.fixture()
def principal() -> CurrentPrincipal:
    return CurrentPrincipal(
        user_id=1,
        user_public_id="live-phase4-user",
        tenant_id=TENANT_ID,
        role="OWNER",
        session_id=1,
        email="phase4@example.com",
        display_name="Phase Four",
    )


@pytest.fixture()
def client(db, config_service, profile_service, principal):
    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    application = shared_app
    application.dependency_overrides[get_db] = lambda: db
    application.dependency_overrides[get_strategy_config_service] = lambda: config_service
    application.dependency_overrides[get_mt5_profile_service] = lambda: profile_service
    application.dependency_overrides[require_current_principal] = principal_dependency
    application.dependency_overrides[require_csrf] = principal_dependency
    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.pop(get_db, None)
        application.dependency_overrides.pop(get_strategy_config_service, None)
        application.dependency_overrides.pop(get_mt5_profile_service, None)
        application.dependency_overrides.pop(require_current_principal, None)
        application.dependency_overrides.pop(require_csrf, None)


def _entitlement(
    db,
    *,
    plan_code: str = "TRADER",
    status: str = "ACTIVE",
    live_allowed: bool = True,
    features: list[str] | None = None,
) -> TenantEntitlement:
    row = db.get(TenantEntitlement, TENANT_ID)
    if row is None:
        row = TenantEntitlement(tenant_id=TENANT_ID)
        db.add(row)
    row.plan_code = plan_code
    row.status = status
    row.live_execution_allowed = live_allowed
    row.features_json = json.dumps(features if features is not None else ["exec.live"])
    db.commit()
    return row


def _profile(db, *, label: str = "Demo profile", trade_mode: int = 0) -> Mt5Profile:
    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label=label,
        login=424242,
        password_encrypted="x",
        server="Demo-Server",
        verified_trade_mode=trade_mode,
        verified_login=424242,
        verified_server="Demo-Server",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile


def _audit_actions(db, config_id: int) -> list[str]:
    rows = db.scalars(
        select(TenantAuditEvent)
        .where(
            TenantAuditEvent.tenant_id == TENANT_ID,
            TenantAuditEvent.resource_type == "STRATEGY_CONFIG",
            TenantAuditEvent.resource_id == str(config_id),
        )
        .order_by(TenantAuditEvent.id.asc())
    ).all()
    return [row.action for row in rows]


def test_user_live_api_full_paid_flow(client, db):
    _entitlement(db)
    profile = _profile(db)

    listed = client.get("/api/strategy-configs/live")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["live_allowed"] is True
    assert [item["label"] for item in body["profiles"]] == ["Demo profile"]
    assert body["configs"] == []

    created = client.post(
        "/api/strategy-configs/live",
        json={"name": "My live breakout", "strategy_names": ["breakout"]},
    )
    assert created.status_code == 200, created.text
    config = created.json()["config"]
    assert config["track"] == "user_live"
    assert config["status"] == "inactive"
    assert config["mt5_profile_id"] is None

    updated = client.patch(
        f"/api/strategy-configs/live/{config['id']}",
        json={"name": "My live breakout v2"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["config"]["name"] == "My live breakout v2"
    assert updated.json()["config"]["version"] == 2

    second = client.post(
        "/api/strategy-configs/live",
        json={"name": "Other live momentum", "strategy_names": ["momentum"]},
    ).json()["config"]

    activated = client.post(
        f"/api/strategy-configs/live/{config['id']}/activate",
        json={"profile_id": profile.id},
    )
    assert activated.status_code == 200, activated.text
    activated_body = activated.json()
    assert activated_body["config"]["status"] == "active"
    assert activated_body["config"]["mt5_profile_id"] == profile.id
    assert activated_body["config"]["profile_label"] == "Demo profile"
    assert (
        activated_body["message"]
        == "Live — your strategy on Demo profile (demo account) is now active."
    )

    conflict = client.post(
        f"/api/strategy-configs/live/{second['id']}/activate",
        json={"profile_id": profile.id},
    )
    assert conflict.status_code == 400
    assert "already runs an active user live strategy config" in conflict.json()["detail"]

    delete_active = client.request("DELETE", f"/api/strategy-configs/live/{config['id']}")
    assert delete_active.status_code == 400
    assert "Deactivate this live strategy before you delete it." in delete_active.json()["detail"]

    deactivated = client.post(f"/api/strategy-configs/live/{config['id']}/deactivate")
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["config"]["status"] == "inactive"
    assert deactivated.json()["config"]["live_disabled_reason"] == "Deactivated by the user"

    deleted = client.request("DELETE", f"/api/strategy-configs/live/{config['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": config["id"]}

    actions = _audit_actions(db, config["id"])
    for action in (
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_UPDATED",
        "STRATEGY_CONFIG_ACTIVATED",
        "STRATEGY_CONFIG_DEACTIVATED",
        "STRATEGY_CONFIG_DELETED",
    ):
        assert action in actions


def test_free_plan_gets_402_on_live_gate_and_can_still_deactivate(client, db, scope, config_service):
    _entitlement(db)
    profile = _profile(db)
    created = client.post(
        "/api/strategy-configs/live",
        json={"name": "Paid live", "strategy_names": ["breakout"]},
    ).json()["config"]
    client.post(
        f"/api/strategy-configs/live/{created['id']}/activate",
        json={"profile_id": profile.id},
    )

    _entitlement(db, plan_code="PAPER", live_allowed=False, features=["exec.paper"])

    listed = client.get("/api/strategy-configs/live")
    assert listed.status_code == 200
    assert listed.json()["live_allowed"] is False
    assert [item["name"] for item in listed.json()["configs"]] == ["Paid live"]

    refused_create = client.post(
        "/api/strategy-configs/live",
        json={"name": "Free live", "strategy_names": ["breakout"]},
    )
    assert refused_create.status_code == 402
    assert refused_create.json()["code"] == "PLAN_REQUIRED"

    refused_update = client.patch(
        f"/api/strategy-configs/live/{created['id']}",
        json={"name": "Rename on free"},
    )
    assert refused_update.status_code == 402
    assert refused_update.json()["code"] == "PLAN_REQUIRED"

    refused_activate = client.post(
        f"/api/strategy-configs/live/{created['id']}/activate",
        json={"profile_id": profile.id},
    )
    assert refused_activate.status_code == 402
    assert refused_activate.json()["code"] == "PLAN_REQUIRED"

    deactivated = client.post(f"/api/strategy-configs/live/{created['id']}/deactivate")
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["config"]["status"] == "inactive"


def test_inactive_subscription_gets_subscription_inactive(client, db):
    _entitlement(db, status="PAST_DUE")

    response = client.post(
        "/api/strategy-configs/live",
        json={"name": "Paused live", "strategy_names": ["breakout"]},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "SUBSCRIPTION_INACTIVE"


def _make_ui_app(db, principal, config_service, profile_service):
    app = create_app()

    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_strategy_config_service] = lambda: config_service
    app.dependency_overrides[get_mt5_profile_service] = lambda: profile_service
    app.dependency_overrides[require_current_principal] = principal_dependency
    app.dependency_overrides[require_csrf] = principal_dependency
    return app


def test_strategy_page_shows_paid_live_controls_and_confirmation(db, scope, config_service, profile_service, principal):
    _entitlement(db)
    profile = _profile(db, label="Demo profile")
    config = config_service.create_user_live_config(
        db, scope, name="My live breakout", strategy_names=["breakout"]
    )
    config_service.activate_user_live_config(db, scope, config["id"], profile.id)

    app = _make_ui_app(db, principal, config_service, profile_service)
    with TestClient(app) as ui_client:
        page = ui_client.get("/ui/strategies")
        assert page.status_code == 200, page.text[:500]
        html = page.text
        assert 'id="user-live-track"' in html
        assert 'id="live-config-form"' in html
        assert 'id="live-activate-panel"' in html
        assert 'id="live-activate-confirm"' in html
        assert "Type ACTIVATE to confirm" in html
        assert "Risk warning" in html
        assert "Live — your strategy on Demo profile (demo account)" in html
        assert "data-live-deactivate=" in html
        assert "data-live-edit=" in html
        assert "data-live-delete=" in html
        assert 'href="#user-live-track"' in html
        assert "Live strategies need a paid plan" not in html


def test_real_funds_profile_and_live_scorecard_on_strategy_page(db, scope, config_service, profile_service, principal):
    _entitlement(db)
    profile = _profile(db, label="Real profile", trade_mode=MT5_TRADE_MODE_REAL)
    config = config_service.create_user_live_config(
        db, scope, name="Real live breakout", strategy_names=["breakout"]
    )
    config_service.activate_user_live_config(db, scope, config["id"], profile.id)
    db.add(
        Trade(
            tenant_id=TENANT_ID,
            symbol="EURUSD",
            side="SELL",
            quantity=0.1,
            price=1.1,
            quote_amount=100.0,
            rsi_value=50.0,
            signal="SELL",
            status="FILLED",
            is_dry_run=False,
            strategy_config_id=config["id"],
            realized_pnl=12.0,
            realized_pnl_pct=1.2,
            fee_amount=1.0,
        )
    )
    db.commit()

    app = _make_ui_app(db, principal, config_service, profile_service)
    with TestClient(app) as ui_client:
        page = ui_client.get("/ui/strategies")
        assert page.status_code == 200, page.text[:500]
        html = page.text
        assert "Live — your strategy on Real profile (real funds)" in html
        assert "Closed live trades" in html
        assert "Not enough live tests yet. Needs 30 closed live trades." in html


def test_strategy_page_locks_live_section_for_free_plan(db, config_service, profile_service, principal):
    _entitlement(db, plan_code="PAPER", live_allowed=False, features=["exec.paper"])

    app = _make_ui_app(db, principal, config_service, profile_service)
    with TestClient(app) as ui_client:
        page = ui_client.get("/ui/strategies")
        assert page.status_code == 200, page.text[:500]
        html = page.text
        assert 'id="user-live-track"' in html
        assert "data-live-locked" in html
        assert "Live strategies need a paid plan" in html
        assert 'href="/ui/billing"' in html
        assert 'id="live-config-form"' not in html
        assert "data-live-activate=" not in html
