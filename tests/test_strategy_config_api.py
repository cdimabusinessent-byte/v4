"""Strategy config API + final guards (TODO item 14 Steps 8 and 10).

The API tests run against a fresh in-memory database. They override the
database, the service, and the principal dependencies, and use a real
TestClient request for every call.
"""

from __future__ import annotations

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import require_csrf, require_current_principal
from app.config import get_settings
from app.database import get_db
from app.domain.strategy.engine import strategy_catalog_names
from app.main import app as shared_app, get_strategy_config_service
from app.models import Base, PaperAccount, StrategyConfig, Tenant, Trade
from app.schemas import Mt5ProfileCreateRequest
from app.services.mt5_profiles import Mt5ProfileService
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import StrategyConfigError, StrategyConfigService
from app.services.strategy_runtime import live_runtime_update, paper_runtime_update
from app.services.tenancy import CurrentPrincipal, TenantScope
from cryptography.fernet import Fernet

TENANT_ID = "api-guards"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    session.add(Tenant(id=TENANT_ID, name="API Guards", status="ACTIVE"))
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
def client(db, config_service):
    principal = CurrentPrincipal(
        user_id=1,
        user_public_id="api-guards-user",
        tenant_id=TENANT_ID,
        role="OWNER",
        session_id=1,
        email="guards@example.com",
        display_name="Guards",
    )

    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    application = shared_app
    application.dependency_overrides[get_db] = lambda: db
    application.dependency_overrides[get_strategy_config_service] = lambda: config_service
    application.dependency_overrides[require_current_principal] = principal_dependency
    application.dependency_overrides[require_csrf] = principal_dependency
    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.pop(get_db, None)
        application.dependency_overrides.pop(get_strategy_config_service, None)
        application.dependency_overrides.pop(require_current_principal, None)
        application.dependency_overrides.pop(require_csrf, None)


def _create(client, name, strategy):
    response = client.post(
        "/api/strategy-configs",
        json={"name": name, "strategy_names": [strategy]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_list_creates_beacon_default_and_shows_catalog(client):
    response = client.get("/api/strategy-configs")
    assert response.status_code == 200

    body = response.json()
    assert body["catalog"] == strategy_catalog_names()
    assert len(body["catalog"]) == 11
    assert body["active_user_paper_id"] is None
    assert [item["track"] for item in body["configs"]] == ["beacon_default"]
    assert body["configs"][0]["locked"] is True
    assert body["configs"][0]["status"] == "active"


def test_create_and_activate_switches_the_old_one_off_with_a_clear_message(client):
    first = _create(client, "Breakout paper", "breakout")
    assert first["config"]["status"] == "active"
    assert first["config"]["simulated"] is True
    assert "Simulated results. Not real trading results." in first["config"]["disclaimer"]

    second = client.post(
        "/api/strategy-configs",
        json={"name": "Momentum paper", "strategy_names": ["momentum"]},
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["switched_off_id"] == first["config"]["id"]
    assert body["message"] == (
        "Momentum paper paper is now active. Breakout paper paper is saved but not active."
    )

    listed = client.get("/api/strategy-configs").json()
    statuses = {item["name"]: item["status"] for item in listed["configs"]}
    assert statuses["Breakout paper"] == "inactive"
    assert statuses["Momentum paper"] == "active"
    assert listed["active_user_paper_id"] == body["config"]["id"]

    reactivated = client.post(f"/api/strategy-configs/{first['config']['id']}/activate")
    assert reactivated.status_code == 200, reactivated.text
    payload = reactivated.json()
    assert payload["switched_off_id"] == body["config"]["id"]
    assert payload["message"] == (
        "Breakout paper paper is now active. Momentum paper paper is saved but not active."
    )


def test_beacon_default_is_locked_through_the_api(client):
    default_id = client.get("/api/strategy-configs").json()["configs"][0]["id"]

    patch = client.patch(f"/api/strategy-configs/{default_id}", json={"name": "Renamed"})
    assert patch.status_code == 403

    deactivate = client.post(f"/api/strategy-configs/{default_id}/deactivate")
    assert deactivate.status_code == 403

    delete = client.request("DELETE", f"/api/strategy-configs/{default_id}")
    assert delete.status_code == 403


def test_one_strategy_rule_is_enforced_through_the_api(client):
    two = client.post(
        "/api/strategy-configs",
        json={"name": "Two strategies", "strategy_names": ["breakout", "momentum"]},
    )
    assert two.status_code == 400
    assert "exactly one strategy" in two.json()["detail"]

    unknown = client.post(
        "/api/strategy-configs",
        json={"name": "Bad strategy", "strategy_names": ["not-a-strategy"]},
    )
    assert unknown.status_code == 400
    assert "Unknown strategy" in unknown.json()["detail"]


def test_update_and_delete_user_paper_config(client):
    created = _create(client, "Editable paper", "breakout")["config"]

    updated = client.patch(
        f"/api/strategy-configs/{created['id']}",
        json={"name": "Edited paper", "strategy_names": ["mean-reversion"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["config"]["name"] == "Edited paper"
    assert updated.json()["config"]["strategy_names"] == ["mean-reversion"]

    deleted = client.request("DELETE", f"/api/strategy-configs/{created['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True

    listed = client.get("/api/strategy-configs").json()
    assert [item["name"] for item in listed["configs"]] == ["Beacon default"]


def test_unknown_config_is_404(client):
    response = client.post("/api/strategy-configs/999999/activate")
    assert response.status_code == 404


def test_user_paper_config_can_never_be_used_for_live_orders(db, scope, config_service):
    """Step 10: the live track only ever resolves the Beacon default."""
    default = config_service.ensure_beacon_default(db, scope)
    paper = config_service.create_user_paper_config(
        db, scope, name="Paper only", strategy_names=["breakout"]
    )

    live = live_runtime_update(db, TENANT_ID)
    assert live["strategy_config_id"] == default["id"]
    assert live["strategy_config_track"] == "beacon_default"
    assert live["strategy_runtime_mode"] == "live"

    paper_update = paper_runtime_update(db, TENANT_ID)
    assert paper_update is not None
    assert paper_update["strategy_config_id"] == paper["id"]
    assert paper_update["strategy_runtime_mode"] == "paper"

    # The MT5 profile (live order path) refuses a user paper config id.
    settings = get_settings().model_copy(
        update={"mt5_profile_encryption_key": Fernet.generate_key().decode("utf-8")}
    )
    profile_service = Mt5ProfileService(settings)
    payload = Mt5ProfileCreateRequest(
        label="Live profile",
        login=12345,
        password="secret-password",
        server="Broker-Server",
        strategy_config_id=paper["id"],
    )
    with pytest.raises(ValueError, match="paper ledger only"):
        profile_service.create_profile(db, payload, scope)

    # The same profile accepts the Beacon default id, and stores it.
    ok_payload = Mt5ProfileCreateRequest(
        label="Live profile",
        login=12345,
        password="secret-password",
        server="Broker-Server",
        strategy_config_id=default["id"],
    )
    created = profile_service.create_profile(db, ok_payload, scope)
    assert created["strategy_config_id"] == default["id"]


def test_beacon_default_is_always_present_and_active(db, scope, config_service):
    config_service.ensure_beacon_default(db, scope)
    first = _create_paper(db, scope, config_service, "Switch me", "breakout")
    _create_paper(db, scope, config_service, "Switch to me", "momentum")

    config_service.set_user_config_active(db, scope, first["id"], active=False)
    default = config_service.ensure_beacon_default(db, scope)
    assert default["track"] == "beacon_default"
    assert default["status"] == "active"
    assert config_service.get_active_beacon_default(db, scope) is not None


def _create_paper(db, scope, config_service, name, strategy):
    return config_service.create_user_paper_config(
        db, scope, name=name, strategy_names=[strategy]
    )


def test_database_index_refuses_a_second_active_user_paper_row(db, scope, config_service):
    config_service.create_user_paper_config(db, scope, name="First active", strategy_names=["breakout"])
    second = config_service.create_user_paper_config(
        db, scope, name="Second saved", strategy_names=["momentum"], active=False
    )
    second_row = config_service.get_config(db, scope, second["id"])
    second_row.status = StrategyConfig.STATUS_ACTIVE
    db.add(second_row)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    active_rows = db.scalars(
        select(StrategyConfig).where(
            StrategyConfig.tenant_id == TENANT_ID,
            StrategyConfig.track == StrategyConfig.TRACK_USER_PAPER,
            StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
        )
    ).all()
    assert len(active_rows) == 1


def test_switched_off_config_makes_no_new_paper_trades_but_open_trades_stay_tagged(
    db, scope, config_service
):
    first = _create_paper(db, scope, config_service, "Old paper", "breakout")
    account = PaperLedgerService().create_account(db, scope, strategy_config_id=first["id"])
    open_trade = Trade(
        tenant_id=TENANT_ID,
        symbol="BTCUSDT",
        side="BUY",
        quantity=0.1,
        price=100.0,
        quote_amount=10.0,
        rsi_value=50.0,
        signal="BUY",
        status="SIMULATED",
        is_dry_run=True,
        strategy_config_id=first["id"],
    )
    db.add(open_trade)
    db.commit()

    second = _create_paper(db, scope, config_service, "New paper", "momentum")
    assert config_service.get_config(db, scope, first["id"]).status == "inactive"

    # The paper runtime now resolves the new active config only.
    update = paper_runtime_update(db, TENANT_ID)
    assert update is not None
    assert update["strategy_config_id"] == second["id"]

    # The old open trade keeps its own config id, and can still be booked
    # against its own paper account (it closes under the old config).
    db.refresh(open_trade)
    assert open_trade.strategy_config_id == first["id"]
    result = PaperLedgerService().record_trade_result(
        db,
        scope,
        account["id"],
        realized_pnl=5.0,
        trade_id=open_trade.id,
    )
    assert result["account"]["strategy_config_id"] == first["id"]

    # A new trade tagged with the switched-off config cannot be booked
    # against the new config's account.
    new_account = PaperLedgerService().create_account(db, scope, strategy_config_id=second["id"])
    with pytest.raises(Exception, match="another strategy config"):
        PaperLedgerService().record_trade_result(
            db,
            scope,
            new_account["id"],
            realized_pnl=5.0,
            trade_id=open_trade.id,
        )
