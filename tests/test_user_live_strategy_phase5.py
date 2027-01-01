"""User live strategy Phase 5: live scorecards and migration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import require_csrf, require_current_principal
from app.config import get_settings
from app.database import get_db
from app.main import app as shared_app
from app.models import (
    Base,
    Mt5Profile,
    StrategyConfig,
    Tenant,
    TenantEntitlement,
    TenantStrategyScorecard,
    Trade,
)
from app.services.strategy_configs import StrategyConfigService
from app.services.tenant_scorecards import TenantScorecardService
from app.services.tenancy import CurrentPrincipal, TenantScope

TENANT_ID = "live-phase5"
OTHER_TENANT_ID = "live-phase5-other"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREVIOUS_REVISION = "20261231_000081_user_live_strategy"
HEAD_REVISION = "20270101_000082_user_live_scorecards"


def _database():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _fixture_db():
    session, factory = _database()
    session.add(Tenant(id=TENANT_ID, name="Live Phase 5", status="ACTIVE"))
    session.add(Tenant(id=OTHER_TENANT_ID, name="Other Live Phase 5", status="ACTIVE"))
    session.commit()
    return session, factory


def _entitlement(db, *, status: str = "ACTIVE", live_allowed: bool = True) -> TenantEntitlement:
    row = db.get(TenantEntitlement, TENANT_ID)
    if row is None:
        row = TenantEntitlement(tenant_id=TENANT_ID)
        db.add(row)
    row.plan_code = "TRADER" if live_allowed else "PAPER"
    row.status = status
    row.live_execution_allowed = live_allowed
    row.features_json = json.dumps(["exec.live"] if live_allowed else ["exec.paper"])
    db.commit()
    return row


def _profile(db, *, tenant_id: str = TENANT_ID, label: str = "Phase 5 demo") -> Mt5Profile:
    profile = Mt5Profile(
        tenant_id=tenant_id,
        owner_id=tenant_id,
        label=label,
        login=515151,
        password_encrypted="x",
        server="Demo-Server",
        verified_trade_mode=0,
        verified_login=515151,
        verified_server="Demo-Server",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile


def _activate_live(db, service: StrategyConfigService, scope: TenantScope, profile: Mt5Profile) -> dict:
    created = service.create_user_live_config(
        db, scope, name="Phase 5 live", strategy_names=["breakout"]
    )
    return service.activate_user_live_config(db, scope, created["id"], profile.id)


def _sell(
    db,
    *,
    config_id: int,
    pnl: float,
    is_dry_run: bool,
    tenant_id: str = TENANT_ID,
    status: str = "FILLED",
    fee: float = 1.0,
) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol="EURUSD",
        side="SELL",
        quantity=0.1,
        price=1.1,
        quote_amount=100.0,
        rsi_value=50.0,
        signal="SELL",
        status=status,
        is_dry_run=is_dry_run,
        strategy_config_id=config_id,
        realized_pnl=pnl,
        realized_pnl_pct=pnl / 10.0,
        fee_amount=fee,
    )
    db.add(trade)
    db.commit()
    return trade


def test_user_live_scorecard_counts_only_live_trades_of_that_config():
    db, _ = _fixture_db()
    scope = TenantScope(tenant_id=TENANT_ID)
    service = StrategyConfigService(get_settings())
    _entitlement(db)
    default = service.ensure_beacon_default(db, scope)
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    other_live = service.create_user_live_config(
        db, scope, name="Other live", strategy_names=["momentum"]
    )

    _sell(db, config_id=configured["id"], pnl=20.0, is_dry_run=False)
    # A paper trade on the same config id, live trades on another config,
    # and the Beacon default trade must never enter this scorecard.
    _sell(db, config_id=configured["id"], pnl=999.0, is_dry_run=True, status="SIMULATED")
    _sell(db, config_id=other_live["id"], pnl=500.0, is_dry_run=False)
    _sell(db, config_id=default["id"], pnl=700.0, is_dry_run=False)

    card = TenantScorecardService().get_scorecard(db, scope, configured["id"])
    assert card["sample_size"] == 1
    assert card["total_realized_pnl"] == 20.0
    assert card["total_fees"] == 1.0
    assert card["track"] == "user_live"
    assert card["evaluation_stage"] == "ACTIVE"
    assert card["config_version"] == 1
    assert card["simulated"] is False
    assert card["disclaimer"] is None
    assert card["metadata"]["track"] == "user_live"

    default_card = TenantScorecardService().get_scorecard(db, scope, default["id"])
    assert default_card["sample_size"] == 1
    assert default_card["total_realized_pnl"] == 700.0
    assert default_card["track"] == "beacon_default"
    db.close()


def test_user_live_scorecard_keeps_one_row_per_version_and_refreshes():
    db, _ = _fixture_db()
    scope = TenantScope(tenant_id=TENANT_ID)
    service = StrategyConfigService(get_settings())
    _entitlement(db)
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    _sell(db, config_id=configured["id"], pnl=10.0, is_dry_run=False)

    scorecards = TenantScorecardService()
    first = scorecards.get_scorecard(db, scope, configured["id"])
    assert first["config_version"] == 1
    assert first["sample_size"] == 1

    service.update_user_live_config(db, scope, configured["id"], name="Phase 5 live v2")
    second = scorecards.get_scorecard(db, scope, configured["id"])
    assert second["config_version"] == 2
    assert second["id"] != first["id"]

    rows = db.scalars(
        select(TenantStrategyScorecard).where(
            TenantStrategyScorecard.strategy_config_id == configured["id"]
        )
    ).all()
    assert {row.config_version for row in rows} == {1, 2}
    assert {row.track for row in rows} == {"user_live"}

    _sell(db, config_id=configured["id"], pnl=-5.0, is_dry_run=False)
    refreshed = scorecards.refresh_scorecard(db, scope, configured["id"])
    assert refreshed["sample_size"] == 2
    assert refreshed["total_realized_pnl"] == 5.0
    listed = scorecards.list_scorecards(db, scope)
    assert "user_live" in {card["track"] for card in listed}
    db.close()


def test_user_live_scorecard_api_routes():
    db, _ = _fixture_db()
    scope = TenantScope(tenant_id=TENANT_ID)
    service = StrategyConfigService(get_settings())
    _entitlement(db)
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    _sell(db, config_id=configured["id"], pnl=12.0, is_dry_run=False)

    principal = CurrentPrincipal(
        user_id=1,
        user_public_id="phase5-user",
        tenant_id=TENANT_ID,
        role="OWNER",
        session_id=1,
        email="phase5@example.com",
        display_name="Phase Five",
    )

    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    previous_scorecard = getattr(shared_app.state, "tenant_scorecard_service", None)
    shared_app.state.tenant_scorecard_service = TenantScorecardService()
    shared_app.dependency_overrides[get_db] = lambda: db
    shared_app.dependency_overrides[require_current_principal] = principal_dependency
    shared_app.dependency_overrides[require_csrf] = principal_dependency
    try:
        with TestClient(shared_app) as client:
            listed = client.get("/api/strategy-configs/scorecards")
            assert listed.status_code == 200, listed.text
            cards = listed.json()["scorecards"]
            live_cards = [card for card in cards if card["track"] == "user_live"]
            assert len(live_cards) == 1
            assert live_cards[0]["strategy_config_id"] == configured["id"]
            assert live_cards[0]["sample_size"] == 1
            assert live_cards[0]["disclaimer"] is None

            one = client.get(f"/api/strategy-configs/{configured['id']}/scorecard")
            assert one.status_code == 200, one.text
            assert one.json()["scorecard"]["track"] == "user_live"

            refreshed = client.post(
                f"/api/strategy-configs/{configured['id']}/scorecard/refresh"
            )
            assert refreshed.status_code == 200, refreshed.text
            assert refreshed.json()["scorecard"]["sample_size"] == 1
    finally:
        shared_app.dependency_overrides.pop(get_db, None)
        shared_app.dependency_overrides.pop(require_current_principal, None)
        shared_app.dependency_overrides.pop(require_csrf, None)
        shared_app.state.tenant_scorecard_service = previous_scorecard
        db.close()


def test_migration_allows_user_live_scorecards_and_downgrade_removes_them(tmp_path: Path):
    db_path = tmp_path / "beacon_live_scorecards.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, HEAD_REVISION)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('mig-sc', 'Mig SC', 'PERSONAL', 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO strategy_configs "
                "(tenant_id, name, track, status, strategy_names, parameters_json, version, "
                "created_at, updated_at) VALUES "
                "('mig-sc', 'Live', 'user_live', 'active', '[\"breakout\"]', '{}', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO strategy_configs "
                "(tenant_id, name, track, status, strategy_names, parameters_json, version, "
                "created_at, updated_at) VALUES "
                "('mig-sc', 'Paper', 'user_paper', 'active', '[\"breakout\"]', '{}', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        ids = {
            row[1]: row[0]
            for row in connection.execute(text("SELECT id, name FROM strategy_configs")).all()
        }
        connection.execute(
            text(
                "INSERT INTO tenant_strategy_scorecards "
                "(tenant_id, strategy_config_id, config_version, track) VALUES "
                "('mig-sc', :live, 1, 'user_live')"
            ),
            {"live": ids["Live"]},
        )
        connection.execute(
            text(
                "INSERT INTO tenant_strategy_scorecards "
                "(tenant_id, strategy_config_id, config_version, track) VALUES "
                "('mig-sc', :paper, 1, 'user_paper')"
            ),
            {"paper": ids["Paper"]},
        )
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION
    assert "tenant_strategy_scorecards" in set(inspect(engine).get_table_names())

    command.downgrade(config, PREVIOUS_REVISION)
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT track, COUNT(*) FROM tenant_strategy_scorecards GROUP BY track")
        ).all()
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert dict(rows) == {"user_paper": 1}
    assert version == PREVIOUS_REVISION
    engine.dispose()


def test_migration_000082_upgrade_path_from_000081(tmp_path: Path):
    db_path = tmp_path / "beacon_live_scorecards_upgrade.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    # Start at the revision before 000082, where user_live configs exist but
    # scorecards only allow beacon_default and user_paper.
    command.upgrade(config, PREVIOUS_REVISION)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('mig-up', 'Mig Up', 'PERSONAL', 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO strategy_configs "
                "(tenant_id, name, track, status, strategy_names, parameters_json, version, "
                "created_at, updated_at) VALUES "
                "('mig-up', 'Paper', 'user_paper', 'active', '[\"breakout\"]', '{}', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO strategy_configs "
                "(tenant_id, name, track, status, strategy_names, parameters_json, version, "
                "created_at, updated_at) VALUES "
                "('mig-up', 'Live', 'user_live', 'active', '[\"breakout\"]', '{}', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        ids = {
            row[1]: row[0]
            for row in connection.execute(text("SELECT id, name FROM strategy_configs")).all()
        }
        connection.execute(
            text(
                "INSERT INTO tenant_strategy_scorecards "
                "(tenant_id, strategy_config_id, config_version, track) VALUES "
                "('mig-up', :paper, 1, 'user_paper')"
            ),
            {"paper": ids["Paper"]},
        )

    # Before 000082 the old check constraint refuses a user_live scorecard.
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenant_strategy_scorecards "
                    "(tenant_id, strategy_config_id, config_version, track) VALUES "
                    "('mig-up', :live, 1, 'user_live')"
                ),
                {"live": ids["Live"]},
            )

    command.upgrade(config, HEAD_REVISION)

    with engine.connect() as connection:
        existing = connection.execute(
            text("SELECT track, COUNT(*) FROM tenant_strategy_scorecards GROUP BY track")
        ).all()
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert dict(existing) == {"user_paper": 1}
    assert version == HEAD_REVISION

    # After 000082 the same row inserts, and unknown tracks are still refused.
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenant_strategy_scorecards "
                "(tenant_id, strategy_config_id, config_version, track) VALUES "
                "('mig-up', :live, 1, 'user_live')"
            ),
            {"live": ids["Live"]},
        )
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenant_strategy_scorecards "
                    "(tenant_id, strategy_config_id, config_version, track) VALUES "
                    "('mig-up', :live, 2, 'bad_track')"
                ),
                {"live": ids["Live"]},
            )
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT track, COUNT(*) FROM tenant_strategy_scorecards GROUP BY track")
        ).all()
    assert dict(rows) == {"user_paper": 1, "user_live": 1}
    engine.dispose()


def test_free_and_expired_tenants_are_refused_for_user_live_configs(db=None, scope=None):
    db, _ = _fixture_db()
    scope = TenantScope(tenant_id=TENANT_ID)
    service = StrategyConfigService(get_settings())
    profile = _profile(db)

    _entitlement(db, live_allowed=False)
    try:
        service.create_user_live_config(
            db, scope, name="Free live", strategy_names=["breakout"]
        )
        raise AssertionError("free tenant created a user live config")
    except Exception as exc:
        assert exc.__class__.__name__ == "PlanRequired"

    _entitlement(db, status="PAST_DUE", live_allowed=True)
    try:
        service.create_user_live_config(
            db, scope, name="Expired live", strategy_names=["breakout"]
        )
        raise AssertionError("expired tenant created a user live config")
    except Exception as exc:
        assert exc.__class__.__name__ == "SubscriptionInactive"

    # Paid demo and real profiles both activate.
    from app.services.tenancy import MT5_TRADE_MODE_REAL

    _entitlement(db)
    real = _profile(db, label="Phase 5 real")
    real.verified_trade_mode = MT5_TRADE_MODE_REAL
    db.add(real)
    db.commit()
    activated = _activate_live(db, service, scope, profile)
    assert activated["status"] == "active"
    second = service.create_user_live_config(
        db, scope, name="Real live", strategy_names=["momentum"]
    )
    real_activated = service.activate_user_live_config(db, scope, second["id"], real.id)
    assert real_activated["status"] == "active"
    assert real_activated["mt5_profile_id"] == real.id
    db.close()
