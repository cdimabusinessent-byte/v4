"""Realistic paper fills and plan-driven paper mode (TODO item 19)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.models import Base, PaperLedgerEntry, Tenant, Trade
from app.services.binance import SymbolRules
from app.services.paper_fills import (
    check_protective_exit,
    paper_fill_price,
    paper_swap,
)
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import TenantScope
from app.services.trading import TradingService


class FakeMarketDataClient:
    def __init__(self, rows: list[list[float]]) -> None:
        self.rows = rows

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[float]]:
        return self.rows[-limit:] if limit > 0 else self.rows

    async def get_exchange_info(self, symbol: str) -> SymbolRules:
        return _rules()


class ExplodingBrokerClient:
    async def get_account_info(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not read a broker account.")

    async def place_market_buy(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not place a broker order.")

    async def place_market_sell(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not place a broker order.")


def _rules() -> SymbolRules:
    return SymbolRules(
        symbol="BTCUSDT",
        base_asset="BTC",
        quote_asset="USDT",
        step_size=Decimal("0.00000100"),
        min_qty=Decimal("0.00001000"),
        min_notional=Decimal("1.00"),
    )


def _db():
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)()


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _settings(**overrides) -> Settings:
    values = dict(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        enabled_strategies="breakout",
        trade_amount_usdt=50,
        fee_rate=0.001,
        dry_run=True,
        ml_enabled=False,
        paper_spread_bps=10.0,
        paper_slippage_bps=5.0,
        paper_swap_rate_daily=0.0001,
        strategy_candle_interval="1h",
    )
    values.update(overrides)
    return Settings(**values)


def _setup(db, tenant_id: str):
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()
    scope = _scope(tenant_id)
    settings = _settings()
    config = StrategyConfigService(settings).create_user_paper_config(
        db, scope, name="Paper breakout", strategy_names=["breakout"]
    )
    account = PaperLedgerService().create_account(
        db, scope, strategy_config_id=config["id"], initial_balance=1_000.0
    )
    return scope, settings, config, account


def test_fill_price_uses_half_spread_and_adverse_slippage():
    settings = _settings(paper_spread_bps=20.0, paper_slippage_bps=10.0)
    buy = paper_fill_price(100.0, "BUY", settings)
    sell = paper_fill_price(100.0, "SELL", settings)

    assert buy.price == pytest.approx(100.0 * 1.001 * 1.001)
    assert sell.price == pytest.approx(100.0 * 0.999 * 0.999)
    assert buy.price > 100.0 > sell.price


def test_swap_is_charged_per_day_and_zero_for_same_day():
    settings = _settings(paper_swap_rate_daily=0.0002)
    now = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)

    assert paper_swap(now, now, 1_000.0, settings) == 0.0
    assert paper_swap(now, now + timedelta(days=2), 1_000.0, settings) == pytest.approx(-0.4)


def test_stop_and_target_use_candle_high_low_with_gap_opens():
    trade = type("TradeStub", (), {"entry_stop_loss": 98.0, "entry_take_profit": 104.0})()
    start = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    after = int(start.timestamp()) + 60

    stop = check_protective_exit(
        trade,
        [{"time": after, "open": 100.0, "high": 101.0, "low": 97.0, "close": 97.5}],
        entry_time=start,
    )
    assert stop["reason"] == "stop_loss"
    assert stop["price"] == 98.0

    gap_stop = check_protective_exit(
        trade,
        [{"time": after, "open": 95.0, "high": 96.0, "low": 94.0, "close": 95.0}],
        entry_time=start,
    )
    assert gap_stop["reason"] == "stop_loss"
    assert gap_stop["price"] == 95.0
    assert gap_stop["gap"] is True

    target = check_protective_exit(
        trade,
        [{"time": after, "open": 100.0, "high": 105.0, "low": 99.0, "close": 104.5}],
        entry_time=start,
    )
    assert target["reason"] == "take_profit"
    assert target["price"] == 104.0

    gap_target = check_protective_exit(
        trade,
        [{"time": after, "open": 106.0, "high": 107.0, "low": 105.0, "close": 106.5}],
        entry_time=start,
    )
    assert gap_target["reason"] == "take_profit"
    assert gap_target["price"] == 106.0
    assert gap_target["gap"] is True

    both = check_protective_exit(
        trade,
        [{"time": after, "open": 100.0, "high": 105.0, "low": 97.0, "close": 101.0}],
        entry_time=start,
    )
    assert both["reason"] == "stop_loss"


def test_candles_before_entry_are_ignored():
    trade = type("TradeStub", (), {"entry_stop_loss": 98.0, "entry_take_profit": 104.0})()
    start = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    before = int(start.timestamp()) - 3600
    result = check_protective_exit(
        trade,
        [{"time": before, "open": 100.0, "high": 105.0, "low": 97.0, "close": 101.0}],
        entry_time=start,
    )
    assert result is None


@pytest.mark.asyncio
async def test_paper_buy_uses_spread_and_slippage_fill():
    engine, db = _db()
    try:
        scope, settings, config, _account = _setup(db, "fills-a")
        snapshot = MarketSnapshot(
            signal_symbol="BTCUSDT",
            market_data_symbol="BTCUSDT",
            execution_symbol="BTCUSDT",
            market_data_provider="binance",
            latest_price=100.0,
            rsi=50.0,
            position_quantity=0.0,
            suggested_action="BUY",
            rules=_rules(),
            stop_loss=98.0,
            take_profit=104.0,
            strategy_config_id=config["id"],
            strategy_config_track="user_paper",
        )
        service = TradingService(
            settings,
            binance_client=FakeMarketDataClient([[0, 100, 101, 99, 100, 1]]),
            mt5_client=ExplodingBrokerClient(),
        )
        original_build = TradingService.build_snapshot_for_symbol

        async def build(self_, db_, symbol, request_id=None, scope=None):
            return snapshot

        TradingService.build_snapshot_for_symbol = build  # type: ignore[method-assign]
        try:
            result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        finally:
            TradingService.build_snapshot_for_symbol = original_build  # type: ignore[method-assign]

        trade = result["trade"]
        assert trade["side"] == "BUY"
        assert trade["fill_price"] == pytest.approx(100.0 * 1.0005 * 1.0005)
        assert trade["fill_price"] > snapshot.latest_price
        assert trade["slippage_pct"] > 0
        assert trade["is_dry_run"] is True
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_candle_stop_exit_books_realized_pnl_commission_and_swap():
    engine, db = _db()
    try:
        scope, settings, config, account = _setup(db, "fills-b")
        entry_time = datetime.now(UTC) - timedelta(days=2)
        buy = Trade(
            tenant_id="fills-b",
            symbol="BTCUSDT",
            signal_symbol="BTCUSDT",
            execution_symbol="BTCUSDT",
            side="BUY",
            quantity=0.5,
            price=100.0,
            quote_amount=50.0,
            rsi_value=50.0,
            signal="BUY",
            status="SIMULATED",
            is_dry_run=True,
            strategy_config_id=config["id"],
            fill_price=100.0,
            entry_stop_loss=98.0,
            entry_take_profit=104.0,
            fee_amount=0.05,
            strategy_weights="{}",
            created_at=entry_time,
        )
        db.add(buy)
        db.commit()
        candle_time = int(entry_time.timestamp()) + 120
        rows = [
            [0, 100, 101, 99, 100, 1],
            [candle_time, 100, 101, 97, 97.5, 1],
        ]
        service = TradingService(
            settings,
            binance_client=FakeMarketDataClient(rows),
            mt5_client=ExplodingBrokerClient(),
        )

        result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)

        assert result["action"] == "SELL"
        assert result["exit_reason"] == "stop_loss"
        assert result["trade"]["fill_price"] == 98.0
        entries = list(
            db.scalars(
                select(PaperLedgerEntry)
                .where(PaperLedgerEntry.account_id == account["id"])
                .order_by(PaperLedgerEntry.id.asc())
            )
        )
        kinds = {entry.kind for entry in entries}
        assert {"DEPOSIT", "REALIZED_PNL", "COMMISSION", "SWAP"} <= kinds
        swap_entry = next(entry for entry in entries if entry.kind == "SWAP")
        assert swap_entry.amount < 0
        refreshed = PaperLedgerService().get_account(db, scope, account["id"])
        assert refreshed.balance == pytest.approx(sum(float(e.amount) for e in entries))
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_plan_paper_cycle_runs_even_when_live_orders_are_armed():
    engine, db = _db()
    try:
        live_settings = _settings(
            dry_run=False,
            execution_provider="binance",
            binance_api_key="test-key",
            binance_api_secret="test-secret",
        )
        assert live_settings.can_place_live_orders is True
        db.add(Tenant(id="fills-c", name="fills-c", status="ACTIVE"))
        db.commit()
        scope = _scope("fills-c")
        config = StrategyConfigService(live_settings).create_user_paper_config(
            db, scope, name="Plan paper", strategy_names=["breakout"]
        )
        PaperLedgerService().create_account(
            db, scope, strategy_config_id=config["id"], initial_balance=1_000.0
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
            rules=_rules(),
            stop_loss=98.0,
            take_profit=104.0,
            strategy_config_id=config["id"],
            strategy_config_track="user_paper",
        )
        service = TradingService(
            live_settings,
            binance_client=FakeMarketDataClient([[0, 100, 101, 99, 100, 1]]),
            mt5_client=ExplodingBrokerClient(),
        )
        original_build = TradingService.build_snapshot_for_symbol

        async def build(self_, db_, symbol, request_id=None, scope=None):
            return snapshot

        TradingService.build_snapshot_for_symbol = build  # type: ignore[method-assign]
        try:
            result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        finally:
            TradingService.build_snapshot_for_symbol = original_build  # type: ignore[method-assign]

        assert result["active"] is True
        assert result["trade"]["side"] == "BUY"
        assert result["trade"]["is_dry_run"] is True
        assert not db.scalar(select(Trade).where(Trade.is_dry_run.is_(False)))
    finally:
        db.close()
        engine.dispose()
