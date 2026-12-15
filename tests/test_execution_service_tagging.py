"""Delegated execution path tags orders with the strategy config id.

The delegated path is ``TradingService.execution``. It builds an
``ExecutionService`` and passes the ``TradingService`` itself into it.
``ExecutionService.execute_buy`` and ``execute_sell`` forward the call
to ``TradingService._execute_buy`` and ``_execute_sell``. There is one
copy of the buy and sell logic, in ``TradingService``.

``TradingService._register_execution_request`` reads the tag from the
snapshot first, then from settings. The ``Trade`` rows read the tag
the same way. These tests prove both rows carry the tag through the
delegated path.

The tests use dry-run mode. In dry-run mode the code makes no broker
call. The stand-in clients fail the test if the code calls them.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.execution import ExecutionService
from app.domain.trading.snapshots import MarketSnapshot
from app.models import Base, ExecutionRequest, StrategyConfig
from app.services.binance import SymbolRules
from app.services.trading import TradingService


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


class _NoBrokerCall:
    """Stand-in clients for dry-run mode.

    Dry-run mode must not call the broker. If the code calls one of
    these methods, the assertion fails and the test fails.
    """

    def _blocked(self, name: str):
        raise AssertionError(f"Dry-run mode must not call broker method {name}.")

    async def get_klines(self, *args, **kwargs):
        return self._blocked("get_klines")

    async def get_exchange_info(self, *args, **kwargs):
        return self._blocked("get_exchange_info")

    async def get_account_info(self, *args, **kwargs):
        return self._blocked("get_account_info")

    async def place_market_buy(self, *args, **kwargs):
        return self._blocked("place_market_buy")

    async def place_market_sell(self, *args, **kwargs):
        return self._blocked("place_market_sell")

    async def get_open_orders(self, *args, **kwargs):
        return self._blocked("get_open_orders")

    async def get_symbol_market_state(self, *args, **kwargs):
        return self._blocked("get_symbol_market_state")

    async def get_open_position_volume(self, *args, **kwargs):
        return self._blocked("get_open_position_volume")

    async def get_open_positions(self, *args, **kwargs):
        return self._blocked("get_open_positions")

    async def get_active_positions_count(self, *args, **kwargs):
        return self._blocked("get_active_positions_count")

    async def get_symbol_specifications(self, *args, **kwargs):
        return self._blocked("get_symbol_specifications")

    async def place_stop_loss_limit_sell(self, *args, **kwargs):
        return self._blocked("place_stop_loss_limit_sell")

    async def check_auto_execution_ready(self, *args, **kwargs):
        return self._blocked("check_auto_execution_ready")


def _rules() -> SymbolRules:
    return SymbolRules(
        symbol="BTCUSDT",
        base_asset="BTC",
        quote_asset="USDT",
        step_size=Decimal("0.001"),
        min_qty=Decimal("0.001"),
        min_notional=Decimal("5.0"),
    )


def _snapshot(strategy_config_id: int | None) -> MarketSnapshot:
    return MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=100.0,
        rsi=50.0,
        position_quantity=0.01,
        suggested_action="BUY",
        rules=_rules(),
        strategy_config_id=strategy_config_id,
        strategy_config_track="user_paper" if strategy_config_id is not None else "",
        confidence=0.8,
        stop_loss=99.0,
        take_profit=101.0,
        regime="trend",
        strategy_names=["trend-following"],
        strategy_details=[{"name": "trend-following", "action": "BUY", "confidence": 0.8}],
        strategy_weights={"trend-following": 1.0},
    )


def _settings(strategy_config_id: int | None = None) -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        trade_amount_usdt=50,
        dry_run=True,
        strategy_config_id=strategy_config_id,
    )


def _config_row(db, name: str) -> StrategyConfig:
    row = StrategyConfig(
        tenant_id="local",
        name=name,
        track=StrategyConfig.TRACK_USER_PAPER,
        status=StrategyConfig.STATUS_ACTIVE,
        strategy_names='["trend-following"]',
        parameters_json="{}",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _delegated_service(settings: Settings) -> TradingService:
    """Build the service with dry-run settings and no broker calls."""
    return TradingService(
        settings,
        binance_client=_NoBrokerCall(),
        mt5_client=_NoBrokerCall(),
    )


def _requests(db, action: str) -> list[ExecutionRequest]:
    return db.scalars(
        select(ExecutionRequest).where(ExecutionRequest.action == action)
    ).all()


def test_execution_service_has_no_fallback_lookup():
    # The explicit helpers replaced the old fallback lookup.
    # A missing helper must fail, not fall back to another object.
    assert "__getattr__" not in vars(ExecutionService)


async def test_delegated_buy_tags_trade_and_request_from_snapshot(db):
    config = _config_row(db, "Buy tag config")
    service = _delegated_service(_settings())
    execution = service.execution

    trade = await execution.execute_buy(db, _snapshot(config.id))

    assert trade.strategy_config_id == config.id
    requests = _requests(db, "BUY")
    assert len(requests) == 1
    assert requests[0].strategy_config_id == config.id


async def test_delegated_sell_tags_trade_and_request_from_snapshot(db):
    config = _config_row(db, "Sell tag config")
    service = _delegated_service(_settings())
    execution = service.execution

    trade = await execution.execute_sell(db, _snapshot(config.id))

    assert trade.strategy_config_id == config.id
    requests = _requests(db, "SELL")
    assert len(requests) == 1
    assert requests[0].strategy_config_id == config.id


async def test_delegated_buy_falls_back_to_settings_tag(db):
    # The snapshot has no tag. The settings have the tag.
    # Both rows must use the settings tag.
    config = _config_row(db, "Fallback tag config")
    service = _delegated_service(_settings(strategy_config_id=config.id))
    execution = service.execution

    trade = await execution.execute_buy(db, _snapshot(None))

    assert trade.strategy_config_id == config.id
    requests = _requests(db, "BUY")
    assert len(requests) == 1
    assert requests[0].strategy_config_id == config.id


async def test_delegated_sell_falls_back_to_settings_tag(db):
    config = _config_row(db, "Sell fallback tag config")
    service = _delegated_service(_settings(strategy_config_id=config.id))
    execution = service.execution

    trade = await execution.execute_sell(db, _snapshot(None))

    assert trade.strategy_config_id == config.id
    requests = _requests(db, "SELL")
    assert len(requests) == 1
    assert requests[0].strategy_config_id == config.id
