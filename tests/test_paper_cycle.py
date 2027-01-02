"""Paper trading cycle (TODO item 14 paper track, item 19 wiring).

The one active user paper config drives a paper-only cycle. It never calls
a broker client. A closed paper trade books its result to that config's
paper account in the paper ledger.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.models import Base, PaperLedgerEntry, Tenant, Trade
from app.services.binance import SymbolRules
from app.services.paper_ledger import PAPER_DISCLAIMER, PaperLedgerService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import TenantScope
from app.services.trading import TradingService


class FakeMarketDataClient:
    """Fake closes for the market data and sizing reads. No broker order path."""

    def __init__(self, closes: list[float]) -> None:
        self.closes = closes

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[float]]:
        rows = [[0, 0, 0, 0, price, 0] for price in self.closes]
        return rows[-limit:] if limit > 0 else rows

    async def get_exchange_info(self, symbol: str) -> SymbolRules:
        return SymbolRules(
            symbol=symbol,
            base_asset="BTC",
            quote_asset="USDT",
            step_size=Decimal("0.00000100"),
            min_qty=Decimal("0.00001000"),
            min_notional=Decimal("1.00"),
        )


class ExplodingBrokerClient:
    """Fails the test if the paper cycle touches a broker order method."""

    async def place_market_buy(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not place a broker buy order.")

    async def place_market_sell(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not place a broker sell order.")

    async def get_account_info(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not read a broker account.")

    async def get_open_orders(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not read broker open orders.")

    async def get_symbol_market_state(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not read broker market state.")

    async def get_active_positions_count(self, *args, **kwargs):
        raise AssertionError("The paper cycle must not read broker positions.")


def _db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return engine, session


def _tenant(db, tenant_id: str) -> None:
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        enabled_strategies="breakout",
        trade_amount_usdt=50,
        fee_rate=0.001,
        dry_run=True,
        ml_enabled=False,
    )


def _paper_config(db, tenant_id: str, *, name: str = "My breakout paper", active: bool = True):
    service = StrategyConfigService(_settings())
    return service.create_user_paper_config(
        db,
        _scope(tenant_id),
        name=name,
        strategy_names=["breakout"],
        active=active,
    )


def _paper_account(db, tenant_id: str, config_id: int, *, initial_balance: float = 10_000.0):
    return PaperLedgerService().create_account(
        db,
        _scope(tenant_id),
        strategy_config_id=config_id,
        initial_balance=initial_balance,
    )


def _trading_service(settings: Settings, closes: list[float]) -> TradingService:
    service = TradingService(
        settings,
        binance_client=FakeMarketDataClient(closes),
        mt5_client=ExplodingBrokerClient(),
    )
    service.binance = ExplodingBrokerClient()
    return service


def _rules() -> SymbolRules:
    return SymbolRules(
        symbol="BTCUSDT",
        base_asset="BTC",
        quote_asset="USDT",
        step_size=Decimal("0.00000100"),
        min_qty=Decimal("0.00001000"),
        min_notional=Decimal("1.00"),
    )


def _snapshot(*, action: str, price: float, position: float, config_id: int) -> MarketSnapshot:
    return MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDT",
        market_data_provider="binance",
        latest_price=price,
        rsi=50.0,
        position_quantity=position,
        suggested_action=action,
        rules=_rules(),
        stop_loss=98.0,
        take_profit=104.0,
        strategy_config_id=config_id,
        strategy_config_track="user_paper",
    )


@pytest.mark.asyncio
async def test_no_active_paper_config_makes_no_paper_trade():
    engine, db = _db()
    try:
        _tenant(db, "cycle-a")
        _paper_config(db, "cycle-a", active=False)
        service = _trading_service(_settings(), [100.0] * 40)

        result = await service.run_paper_cycle(db, _scope("cycle-a"))

        assert result["paper"] is True
        assert result["active"] is False
        assert result["strategy_config_id"] is None
        assert result["trade"] is None
        assert db.scalars(select(Trade)).all() == []
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_active_paper_config_books_closed_sell_to_its_ledger_account():
    engine, db = _db()
    try:
        _tenant(db, "cycle-b")
        config = _paper_config(db, "cycle-b")
        account = _paper_account(db, "cycle-b", config["id"], initial_balance=1_000.0)
        service = _trading_service(_settings(), [100.0] * 40)
        scope = _scope("cycle-b")

        # The inner paper service is built inside run_paper_cycle_for_symbol,
        # so stub build_snapshot_for_symbol at class level. BUY first, then SELL.
        buy_snapshot = _snapshot(action="BUY", price=100.0, position=0.0, config_id=config["id"])
        sell_snapshot = _snapshot(action="SELL", price=110.0, position=0.5, config_id=config["id"])
        state = {"sell_next": False}
        original_build = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            return sell_snapshot if state["sell_next"] else buy_snapshot

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore[method-assign]
        try:
            buy_result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
            assert buy_result["trade"]["side"] == "BUY"
            assert buy_result["trade"]["is_dry_run"] is True
            bought = db.scalar(select(Trade).where(Trade.side == "BUY"))
            assert bought.strategy_config_id == config["id"]

            state["sell_next"] = True
            sell_result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
            assert sell_result["trade"]["side"] == "SELL"
            assert sell_result["trade"]["is_dry_run"] is True
            assert sell_result["paper_account"]["id"] == account["id"]
        finally:
            TradingService.build_snapshot_for_symbol = original_build  # type: ignore[method-assign]

        entries = list(
            db.scalars(
                select(PaperLedgerEntry)
                .where(PaperLedgerEntry.account_id == account["id"])
                .order_by(PaperLedgerEntry.id.asc())
            )
        )
        kinds = [entry.kind for entry in entries]
        assert kinds[0] == "DEPOSIT"
        assert "REALIZED_PNL" in kinds
        assert "COMMISSION" in kinds

        refreshed = PaperLedgerService().get_account(db, scope, account["id"])
        entry_sum = round(sum(float(entry.amount) for entry in entries), 6)
        assert refreshed.balance == pytest.approx(entry_sum)
        assert refreshed.balance != 1_000.0
        assert sell_result["paper_account"]["balance"] == pytest.approx(refreshed.balance)
        assert sell_result["disclaimer"] == PAPER_DISCLAIMER
        assert not db.scalar(select(Trade).where(Trade.is_dry_run.is_(False)))
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_switched_off_paper_config_keeps_its_open_trade_but_gets_no_new_buy():
    engine, db = _db()
    try:
        _tenant(db, "cycle-c")
        scope = _scope("cycle-c")
        first = _paper_config(db, "cycle-c", name="First paper")
        second = _paper_config(db, "cycle-c", name="Second paper")  # switches first off
        _paper_account(db, "cycle-c", second["id"], initial_balance=1_000.0)
        account = _paper_account(db, "cycle-c", first["id"], initial_balance=1_000.0)

        trade = Trade(
            tenant_id="cycle-c",
            symbol="BTCUSDT",
            side="BUY",
            quantity=0.5,
            price=100.0,
            quote_amount=50.0,
            rsi_value=50.0,
            signal="BUY",
            status="SIMULATED",
            is_dry_run=True,
            strategy_config_id=first["id"],
            strategy_weights="{}",
        )
        db.add(trade)
        db.commit()

        service = _trading_service(_settings(), [100.0] * 40)
        sell_snapshot = _snapshot(action="SELL", price=110.0, position=0.5, config_id=first["id"])

        original_build = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            return sell_snapshot

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore[method-assign]
        try:
            result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        finally:
            TradingService.build_snapshot_for_symbol = original_build  # type: ignore[method-assign]

        # The sell still closes the old config's open trade and books to its
        # own paper account. No new buy is made for the switched-off config.
        assert result["trade"]["side"] == "SELL"
        assert result["paper_account"]["id"] == account["id"]
        buys = list(
            db.scalars(
                select(Trade).where(
                    Trade.side == "BUY",
                    Trade.strategy_config_id == first["id"],
                )
            )
        )
        assert [item.id for item in buys] == [trade.id]
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_closed_paper_lot_cannot_be_sold_twice():
    engine, db = _db()
    try:
        _tenant(db, "cycle-twice")
        config = _paper_config(db, "cycle-twice")
        account = _paper_account(db, "cycle-twice", config["id"], initial_balance=1_000.0)
        service = _trading_service(_settings(), [100.0] * 40)
        scope = _scope("cycle-twice")

        buy_snapshot = _snapshot(action="BUY", price=100.0, position=0.0, config_id=config["id"])
        sell_snapshot = _snapshot(action="SELL", price=110.0, position=0.5, config_id=config["id"])
        calls = {"n": 0}
        original_build = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            calls["n"] += 1
            return buy_snapshot if calls["n"] == 1 else sell_snapshot

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore[method-assign]
        try:
            buy_result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
            assert buy_result["trade"]["side"] == "BUY"

            first_sell = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
            assert first_sell["trade"]["side"] == "SELL"

            second_sell = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
            assert second_sell.get("execution_block") == "No open paper trade to close."
        finally:
            TradingService.build_snapshot_for_symbol = original_build  # type: ignore[method-assign]

        sells = list(db.scalars(select(Trade).where(Trade.side == "SELL")))
        assert len(sells) == 1
    finally:
        db.close()
        engine.dispose()
