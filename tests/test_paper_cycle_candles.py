"""Paper cycle on real fake candles (no stubbed snapshot).

The candles are generated with the same shapes as tests/test_signal_contract.py.
A two-strategy engine votes BUY on the up window. The one-strategy paper
engine votes BUY too, but its action stays HOLD: the engine needs two
agreeing contributors. So the one-strategy paper cycle makes no trade on
this window, and that vote is asserted directly from the engine.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.models import Base, Tenant, Trade
from app.services.binance import SymbolRules
from app.services.bot_runtime import run_paper_cycles_for_tenants
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import TenantScope
from app.services.trading import TradingService

CANDLE_LIMIT = 120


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
        strategy_min_confidence_threshold_buy=0.0,
        strategy_min_confidence_threshold_sell=0.0,
        strategy_min_confidence_threshold=0.0,
    )


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


@pytest.mark.asyncio
async def test_paper_cycle_on_real_candles_votes_buy_but_stays_flat_for_one_strategy():
    engine, db = _db()
    try:
        db.add(Tenant(id="candles-a", name="candles-a", status="ACTIVE"))
        db.commit()
        scope = _scope("candles-a")
        config = StrategyConfigService(_settings("trend-following")).create_user_paper_config(
            db, scope, name="Trend paper", strategy_names=["trend-following"]
        )
        PaperLedgerService().create_account(
            db, scope, strategy_config_id=config["id"], initial_balance=1_000.0
        )

        up_series = _make_series(2, drift=0.0006)
        buy_end = 171  # first BUY window for the two-strategy engine (probe-verified)

        # The two-strategy engine signals BUY on these real candles.
        two_engine = StrategyEngine(_settings("trend-following,momentum"))
        two_decision = two_engine.evaluate(_window(up_series, buy_end), "1h")
        assert two_decision.action == "BUY"

        # The one-strategy paper engine votes BUY at the same window. Its
        # action stays HOLD because one contributor is not enough quorum.
        one_engine = StrategyEngine(_settings("trend-following"))
        one_decision = one_engine.evaluate(_window(up_series, buy_end), "1h")
        votes = [(signal.name, signal.action) for signal in one_decision.all_strategies]
        assert ("trend-following", "BUY") in votes
        assert one_decision.action == "HOLD"

        # End to end through the paper cycle on the same candles: flat, no trade.
        service = TradingService(
            _settings("trend-following"),
            binance_client=FakeMarketDataClient(up_series, buy_end),
        )
        result = await service.run_paper_cycle_for_symbol(db, "BTCUSDT", scope=scope)
        assert result["active"] is True
        assert result["action"] == "HOLD"
        assert result["trade"] is None
        assert db.scalars(select(Trade)).all() == []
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
            binance_client=FakeMarketDataClient(series, 171),
        )

        results = await run_paper_cycles_for_tenants(db, service)

        assert [item["tenant_id"] for item in results] == ["loop-a"]
        assert results[0]["active"] is True
        assert results[0]["paper"] is True
        assert results[0]["strategy_config_id"] == 1
        assert results[0]["trade"] is None
        assert db.scalars(select(Trade)).all() == []
    finally:
        db.close()
        engine.dispose()
