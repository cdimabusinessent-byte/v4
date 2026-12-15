"""Paper cycle on real fake candles (no stubbed snapshot).

Candles use the same generated shapes as tests/test_signal_contract.py.
A user paper config holds one strategy, so the paper engine must allow
that one strategy to act on its own vote. The live engine still needs
two agreeing contributors. Here the one-strategy paper engine buys on
the up series, sells on the down series, and books the closed result to
its paper ledger. The broker client must never be called.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine, StrategyEngine
from app.models import Base, PaperLedgerEntry, Tenant, Trade
from app.services.binance import SymbolRules
from app.services.bot_runtime import run_paper_cycles_for_tenants
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import TenantScope
from app.services.trading import TradingService

CANDLE_LIMIT = 120
BUY_END = 125  # first BUY window for the one-strategy paper engine (probe-verified; +1 for closed-bar rule)
SELL_END = 99  # first SELL window on the down series (probe-verified; closed-bar rule)


class FakeBrokerClient:
    """Any broker call fails the test. Paper trades must never call it."""

    def __getattr__(self, name: str):
        raise AssertionError(f"Broker called during a paper trade: {name}")


class FakeMarketDataClient:
    """Serves real candle rows from a generated series window."""

    def __init__(self, series: dict[str, list[float]], end: int) -> None:
        self.rows = _rows_from(series, end)

    async def get_klines(self, symbol: str, interval: str, limit: int) -> list[list[float]]:
        return self.rows[-limit:] if limit > 0 else self.rows

    async def get_exchange_info(self, symbol: str) -> SymbolRules:
        return SymbolRules(
            symbol=symbol,
            base_asset="BTC",
            quote_asset="USDT",
            step_size=Decimal("0.00000100"),
            min_qty=Decimal("0.00001000"),
            min_notional=Decimal("1.00"),
        )


def _make_series(seed: int, n: int = 280, drift: float = 0.0006, vol: float = 0.0012):
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def _window(series, end):
    n = end + 1
    return {key: values[:n] for key, values in series.items()}


def _rows_from(series, end):
    n = end + 1
    cols = [series[key][:n] for key in ("opens", "highs", "lows", "closes", "volumes")]
    rows = [[0, o, h, l, c, v] for o, h, l, c, v in zip(*cols)]
    return rows[-CANDLE_LIMIT:]


def _db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return engine, session


def _settings(enabled: str) -> Settings:
    # Default confidence gates (buy 0.6, sell 0.3) are kept on purpose.
    # The paper test must pass with the normal gates, not weakened ones.
    return Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        enabled_strategies=enabled,
        trade_amount_usdt=50,
        fee_rate=0.001,
        dry_run=True,
        ml_enabled=False,
        candle_limit=CANDLE_LIMIT,
    )


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


@pytest.mark.asyncio
async def test_one_strategy_paper_engine_buys_and_sells_on_real_candles_and_books_to_ledger():
    engine, db = _db()
    try:
        db.add(Tenant(id="candles-a", name="candles-a", status="ACTIVE"))
        db.commit()
        scope = _scope("candles-a")
        config = StrategyConfigService(_settings("trend-following")).create_user_paper_config(
            db, scope, name="Trend paper", strategy_names=["trend-following"]
        )
        account = PaperLedgerService().create_account(
            db, scope, strategy_config_id=config["id"], initial_balance=1_000.0
        )

        up_series = _make_series(2, drift=0.0006)
        down_series = _make_series(3, drift=-0.0006)

        # Live rule is unchanged: without the paper flag, one contributor
        # can never make the engine trade.
        live_engine = StrategyEngine(_settings("trend-following"))
        live_decision = live_engine.evaluate(_window(up_series, BUY_END), "1h")
        assert live_decision.action == "HOLD"

        # Paper rule: the same one strategy acts on its own vote on paper.
        paper_engine = PaperStrategyEngine(_settings("trend-following"))
        paper_decision = paper_engine.evaluate(_window(up_series, BUY_END), "1h")
        assert paper_decision.action == "BUY"

        service = TradingService(
            _settings("trend-following"),
            binance_client=FakeMarketDataClient(up_series, BUY_END),
        )
        service.mt5 = FakeBrokerClient()

        buy_result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        assert buy_result["active"] is True
        assert buy_result["action"] == "BUY"
        assert buy_result.get("execution_block") is None
        assert buy_result["trade"] is not None
        assert buy_result["trade"]["side"] == "BUY"
        assert buy_result["strategy_config_id"] == config["id"]
        assert buy_result["trade"]["is_dry_run"] is True

        service.binance = FakeMarketDataClient(down_series, SELL_END)
        sell_result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        assert sell_result["action"] == "SELL"
        assert sell_result.get("execution_block") is None
        assert sell_result["trade"] is not None
        assert sell_result["trade"]["side"] == "SELL"
        assert sell_result["strategy_config_id"] == config["id"]

        entries = list(
            db.scalars(
                select(PaperLedgerEntry)
                .where(PaperLedgerEntry.account_id == account["id"])
                .order_by(PaperLedgerEntry.id.asc())
            )
        )
        kinds = [entry.kind for entry in entries]
        assert "DEPOSIT" in kinds
        assert "REALIZED_PNL" in kinds
        assert "COMMISSION" in kinds

        account_row = PaperLedgerService().get_account_for_config(db, scope, config["id"])
        assert account_row is not None
        entry_sum = round(sum(entry.amount for entry in entries), 8)
        assert entry_sum == pytest.approx(account_row.balance)

        trades = list(db.scalars(select(Trade).order_by(Trade.id.asc())))
        assert [trade.side for trade in trades] == ["BUY", "SELL"]
        assert all(trade.strategy_config_id == config["id"] for trade in trades)
        assert all(trade.is_dry_run for trade in trades)
    finally:
        db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_background_loop_helper_runs_paper_cycle_for_active_tenant_only():
    engine, db = _db()
    try:
        db.add(Tenant(id="loop-a", name="loop-a", status="ACTIVE"))
        db.add(Tenant(id="loop-b", name="loop-b", status="ACTIVE"))
        db.commit()
        StrategyConfigService(_settings("trend-following")).create_user_paper_config(
            db, _scope("loop-a"), name="A paper", strategy_names=["trend-following"]
        )
        # loop-b has no paper config, so the loop must skip it.
        PaperLedgerService().create_account(
            db, _scope("loop-a"), strategy_config_id=1, initial_balance=1_000.0
        )

        series = _make_series(2, drift=0.0006)
        service = TradingService(
            _settings("trend-following"),
            binance_client=FakeMarketDataClient(series, BUY_END),
        )
        service.mt5 = FakeBrokerClient()

        results = await run_paper_cycles_for_tenants(db, service)

        assert [item["tenant_id"] for item in results] == ["loop-a"]
        assert results[0]["active"] is True
        assert results[0]["paper"] is True
        assert results[0]["strategy_config_id"] == 1
        assert results[0]["action"] == "BUY"
        assert results[0]["trade"] is not None
        assert results[0]["trade"]["side"] == "BUY"
        trades = list(db.scalars(select(Trade)))
        assert len(trades) == 1 and trades[0].side == "BUY"
    finally:
        db.close()
        engine.dispose()
