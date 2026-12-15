"""Strategy config service (TODO item 14, Step 5)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models import Base, PaperAccount, StrategyConfig, Tenant
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import (
    BEACON_DEFAULT_NAME,
    StrategyConfigError,
    StrategyConfigService,
)
from app.services.tenancy import TenantScope


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _tenant(db, tenant_id: str) -> Tenant:
    tenant = Tenant(id=tenant_id, name=tenant_id, status="ACTIVE")
    db.add(tenant)
    db.commit()
    return tenant


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _service() -> StrategyConfigService:
    return StrategyConfigService(Settings(enabled_strategies="trend-following,breakout"))


def test_ensure_beacon_default_creates_one_active_locked_config(db):
    _tenant(db, "cfg-a")
    service = _service()
    scope = _scope("cfg-a")

    first = service.ensure_beacon_default(db, scope)
    assert first["name"] == BEACON_DEFAULT_NAME
    assert first["track"] == "beacon_default"
    assert first["status"] == "active"
    assert first["locked"] is True
    assert first["strategy_names"] == ["trend-following", "breakout"]
    assert first["version"] == 1

    second = service.ensure_beacon_default(db, scope)
    assert second["id"] == first["id"]
    rows = db.query(StrategyConfig).filter_by(tenant_id="cfg-a", track="beacon_default").all()
    assert len(rows) == 1
    assert rows[0].status == "active"


def test_ensure_beacon_default_reactivates_an_inactive_row(db):
    _tenant(db, "cfg-b")
    inactive = StrategyConfig(
        tenant_id="cfg-b",
        name=BEACON_DEFAULT_NAME,
        track="beacon_default",
        status="inactive",
        strategy_names='["trend-following"]',
    )
    db.add(inactive)
    db.commit()

    result = _service().ensure_beacon_default(db, _scope("cfg-b"))
    assert result["id"] == inactive.id
    assert result["status"] == "active"
    assert result["strategy_names"] == ["trend-following"]
    assert db.query(StrategyConfig).filter_by(tenant_id="cfg-b").count() == 1


def test_beacon_default_is_locked_for_the_user(db):
    _tenant(db, "cfg-c")
    service = _service()
    scope = _scope("cfg-c")
    default = service.ensure_beacon_default(db, scope)

    with pytest.raises(StrategyConfigError, match="locked"):
        service.update_user_paper_config(db, scope, default["id"], name="Renamed")
    with pytest.raises(StrategyConfigError, match="locked"):
        service.set_user_config_active(db, scope, default["id"], active=False)
    with pytest.raises(StrategyConfigError, match="locked"):
        service.delete_user_paper_config(db, scope, default["id"])

    row = service.get_config(db, scope, default["id"])
    assert row.name == BEACON_DEFAULT_NAME
    assert row.status == "active"


def test_user_paper_configs_hold_one_strategy_and_only_one_is_active(db):
    _tenant(db, "cfg-d")
    service = _service()
    scope = _scope("cfg-d")
    service.ensure_beacon_default(db, scope)

    first = service.create_user_paper_config(
        db,
        scope,
        name="My breakout",
        strategy_names=["breakout"],
        parameters={"breakout": {"lookback": 55, "min_volume_z": 1.5}},
    )
    # A second active user config switches the first off in the same call.
    second = service.create_user_paper_config(
        db, scope, name="My reversion", strategy_names=["mean-reversion"]
    )
    assert first["track"] == "user_paper"
    assert first["status"] == "active"
    assert first["locked"] is False
    assert first["simulated"] is True
    assert "Simulated results. Not real trading results." in first["disclaimer"]
    assert first["strategy_names"] == ["breakout"]
    assert first["parameters"] == {"breakout": {"lookback": 55.0, "min_volume_z": 1.5}}
    assert second["id"] != first["id"]
    assert service.get_config(db, scope, first["id"]).status == "inactive"
    assert service.get_active_user_paper_config(db, scope).id == second["id"]

    # The Beacon default stays active when user paper configs are added.
    listed = service.list_configs(db, scope)
    assert [item["track"] for item in listed] == ["beacon_default", "user_paper", "user_paper"]
    assert service.get_active_beacon_default(db, scope) is not None

    updated = service.update_user_paper_config(
        db,
        scope,
        first["id"],
        name="Breakout v2",
        strategy_names=["breakout"],
        parameters={"breakout": {"lookback": 60}},
    )
    assert updated["name"] == "Breakout v2"
    assert updated["strategy_names"] == ["breakout"]
    assert updated["parameters"] == {"breakout": {"lookback": 60.0}}
    assert updated["version"] == 2

    deactivated = service.set_user_config_active(db, scope, second["id"], active=False)
    assert deactivated["status"] == "inactive"
    assert service.get_active_user_paper_config(db, scope) is None
    assert service.get_active_beacon_default(db, scope) is not None
    reactivated = service.set_user_config_active(db, scope, first["id"], active=True)
    assert reactivated["status"] == "active"
    assert service.get_active_user_paper_config(db, scope).id == first["id"]
    # Reactivating one switches the other off; it stays saved.
    again = service.set_user_config_active(db, scope, second["id"], active=True)
    assert again["status"] == "active"
    assert service.get_config(db, scope, first["id"]).status == "inactive"
    assert service.get_active_user_paper_config(db, scope).id == second["id"]


def test_parameters_for_a_removed_strategy_are_rejected_on_update(db):
    _tenant(db, "cfg-e")
    service = _service()
    scope = _scope("cfg-e")
    config = service.create_user_paper_config(
        db,
        scope,
        name="With params",
        strategy_names=["breakout"],
        parameters={"breakout": {"lookback": 50}},
    )
    with pytest.raises(StrategyConfigError, match="not selected"):
        service.update_user_paper_config(db, scope, config["id"], strategy_names=["mean-reversion"])
    # Clearing the parameters lets the strategy list change.
    updated = service.update_user_paper_config(
        db, scope, config["id"], strategy_names=["mean-reversion"], parameters={}
    )
    assert updated["strategy_names"] == ["mean-reversion"]
    assert updated["parameters"] == {}


def test_strategy_config_validation_errors(db):
    _tenant(db, "cfg-f")
    service = _service()
    scope = _scope("cfg-f")

    with pytest.raises(StrategyConfigError, match="reserved"):
        service.create_user_paper_config(db, scope, name="Beacon default", strategy_names=["breakout"])
    with pytest.raises(StrategyConfigError, match="name is required"):
        service.create_user_paper_config(db, scope, name="  ", strategy_names=["breakout"])
    with pytest.raises(StrategyConfigError, match="at least one strategy"):
        service.create_user_paper_config(db, scope, name="Empty", strategy_names=[])
    with pytest.raises(StrategyConfigError, match="exactly one strategy"):
        service.create_user_paper_config(
            db, scope, name="Two strategies", strategy_names=["breakout", "momentum"]
        )
    with pytest.raises(StrategyConfigError, match="Unknown strategy"):
        service.create_user_paper_config(db, scope, name="Bad", strategy_names=["not-a-strategy"])
    with pytest.raises(StrategyConfigError, match="Unknown parameter"):
        service.create_user_paper_config(
            db,
            scope,
            name="Bad param",
            strategy_names=["breakout"],
            parameters={"breakout": {"nope": 1}},
        )
    with pytest.raises(StrategyConfigError, match="between"):
        service.create_user_paper_config(
            db,
            scope,
            name="Out of range",
            strategy_names=["breakout"],
            parameters={"breakout": {"lookback": 500}},
        )
    with pytest.raises(StrategyConfigError, match="not selected"):
        service.create_user_paper_config(
            db,
            scope,
            name="Not selected param",
            strategy_names=["breakout"],
            parameters={"mean-reversion": {"z_threshold": 2.0}},
        )

    service.create_user_paper_config(db, scope, name="Mine", strategy_names=["breakout"])
    with pytest.raises(StrategyConfigError, match="already exists"):
        service.create_user_paper_config(db, scope, name="Mine", strategy_names=["breakout"])


def test_deleting_user_config_with_paper_account_is_refused(db):
    _tenant(db, "cfg-g")
    service = _service()
    scope = _scope("cfg-g")
    config = service.create_user_paper_config(db, scope, name="Has account", strategy_names=["breakout"])
    account = PaperLedgerService().create_account(db, scope, strategy_config_id=config["id"])
    assert db.query(PaperAccount).filter_by(id=account["id"]).one() is not None

    with pytest.raises(StrategyConfigError, match="paper account"):
        service.delete_user_paper_config(db, scope, config["id"])
    assert service.get_config(db, scope, config["id"]).id == config["id"]


def test_delete_user_config_without_account_succeeds(db):
    _tenant(db, "cfg-h")
    service = _service()
    scope = _scope("cfg-h")
    config = service.create_user_paper_config(db, scope, name="No account", strategy_names=["breakout"])
    service.delete_user_paper_config(db, scope, config["id"])
    with pytest.raises(StrategyConfigError, match="not found"):
        service.get_config(db, scope, config["id"])


def test_strategy_configs_are_tenant_scoped(db):
    _tenant(db, "cfg-i")
    _tenant(db, "cfg-j")
    service = _service()
    mine = service.create_user_paper_config(db, _scope("cfg-i"), name="Mine", strategy_names=["breakout"])

    assert service.list_configs(db, _scope("cfg-j")) == []
    with pytest.raises(StrategyConfigError, match="not found"):
        service.get_config(db, _scope("cfg-j"), mine["id"])
    with pytest.raises(StrategyConfigError, match="not found"):
        service.update_user_paper_config(db, _scope("cfg-j"), mine["id"], name="Stolen")
    # Each tenant gets its own Beacon default.
    other_default = service.ensure_beacon_default(db, _scope("cfg-j"))
    assert other_default["id"] != mine["id"]
    assert len(service.list_configs(db, _scope("cfg-j"))) == 1
