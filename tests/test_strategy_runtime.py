"""Runtime config lookup and order tagging (TODO item 14, Steps 6-7)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.trading.snapshots import MarketSnapshot, trade_to_dict
from app.models import Base, StrategyConfig, Tenant, Trade
from app.services.binance import SymbolRules
from app.services.strategy_configs import StrategyConfigService
from app.services.strategy_runtime import (
    RUNTIME_MODE_LIVE,
    RUNTIME_MODE_PAPER,
    apply_config_to_engine,
    get_active_config,
    live_runtime_update,
    paper_runtime_update,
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


def test_live_runtime_update_uses_active_beacon_default(db):
    _tenant(db, "rt-a")
    scope = _scope("rt-a")
    service = _service()
    default = service.ensure_beacon_default(db, scope)

    update = live_runtime_update(db, "rt-a")
    assert update["strategy_config_id"] == default["id"]
    assert update["strategy_config_track"] == "beacon_default"
    assert update["strategy_runtime_mode"] == RUNTIME_MODE_LIVE
    assert update["enabled_strategies"] == "trend-following,breakout"

    settings = Settings(enabled_strategies="trend-following,breakout").model_copy(update=update)
    engine = StrategyEngine(settings)
    assert engine.active_strategy_names == ["trend-following", "breakout"]


def test_paper_runtime_update_is_one_strategy_and_none_when_inactive(db):
    _tenant(db, "rt-b")
    scope = _scope("rt-b")
    service = _service()
    service.ensure_beacon_default(db, scope)

    # No active user paper config: the paper track must make no trades.
    assert paper_runtime_update(db, "rt-b") is None

    config = service.create_user_paper_config(
        db,
        scope,
        name="My breakout",
        strategy_names=["breakout"],
        parameters={"breakout": {"lookback": 55}},
    )
    update = paper_runtime_update(db, "rt-b")
    assert update is not None
    assert update["strategy_config_id"] == config["id"]
    assert update["strategy_config_track"] == "user_paper"
    assert update["strategy_runtime_mode"] == RUNTIME_MODE_PAPER
    assert update["enabled_strategies"] == "breakout"
    assert json.loads(update["strategy_parameters_json"]) == {"breakout": {"lookback": 55.0}}

    settings = Settings(enabled_strategies="trend-following,breakout").model_copy(update=update)
    engine = StrategyEngine(settings, strategy_parameters=json.loads(update["strategy_parameters_json"]))
    apply_config_to_engine(engine, get_active_config(db, "rt-b", StrategyConfig.TRACK_USER_PAPER))
    assert engine.active_strategy_names == ["breakout"]
    assert engine.strategy_parameters == {"breakout": {"lookback": 55.0}}

    # The live track is unchanged by the active paper config.
    live = live_runtime_update(db, "rt-b")
    assert live["strategy_config_track"] == "beacon_default"
    assert live["strategy_runtime_mode"] == RUNTIME_MODE_LIVE


def test_snapshots_and_trades_carry_the_config_id(db):
    _tenant(db, "rt-c")
    scope = _scope("rt-c")
    service = _service()
    config = service.create_user_paper_config(
        db, scope, name="My trend", strategy_names=["trend-following"]
    )

    rules = SymbolRules(
        symbol="BTCUSDT",
        base_asset="BTC",
        quote_asset="USDT",
        step_size=0.001,
        min_qty=0.001,
        min_notional=5.0,
    )
    snapshot = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=100.0,
        rsi=50.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=rules,
        strategy_config_id=config["id"],
        strategy_config_track="user_paper",
    )
    assert snapshot.strategy_config_id == config["id"]

    trade = Trade(
        tenant_id="rt-c",
        symbol="BTCUSDT",
        side="BUY",
        quantity=0.1,
        price=100.0,
        quote_amount=10.0,
        rsi_value=50.0,
        signal="BUY",
        status="SIMULATED",
        is_dry_run=True,
        strategy_config_id=snapshot.strategy_config_id,
        strategy_weights="{}",
    )
    db.add(trade)
    db.commit()
    payload = trade_to_dict(trade)
    assert payload["strategy_config_id"] == config["id"]


def test_live_runtime_update_falls_back_without_config_row(db):
    _tenant(db, "rt-d")
    assert live_runtime_update(db, "rt-d") == {}
    assert paper_runtime_update(db, "rt-d") is None
