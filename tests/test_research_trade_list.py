"""Focused tests for the Research Lab trade list in backtest results."""

from __future__ import annotations

import os

from app.config import Settings
from app.services.trading import TradingService
from tests.test_trading import AlwaysBuyEngine, FakeMt5Client
from tests.test_trading_golden import MT5_CLOSES180

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", "test-key-12345678901234567890")


def make_service() -> TradingService:
    settings = Settings(
        database_url="sqlite:///:memory:",
        market_data_provider="mt5",
        execution_provider="mt5",
        mt5_symbol="EURUSD",
        mt5_symbols="EURUSD,GBPUSD",
        backtest_random_seed=77,
    )
    service = TradingService(settings, mt5_client=FakeMt5Client(MT5_CLOSES180))
    service.strategy_engine = AlwaysBuyEngine()
    return service


async def test_backtest_result_includes_trade_list_with_expected_fields():
    result = await make_service().run_backtest(history_limit=160, market_data_symbol="EURUSD")

    assert "oos_trades" in result
    trades = result["oos_trades"]
    assert isinstance(trades, list)
    assert len(trades) == 24
    required = {
        "entry_time",
        "exit_time",
        "side",
        "entry_price",
        "exit_price",
        "quantity",
        "realized_pnl",
        "reason",
        "win",
    }
    for trade in trades:
        assert required.issubset(trade.keys())
        assert trade["side"] == "long"
        assert trade["reason"] in {"stop_loss", "take_profit", "signal_exit"}
        assert isinstance(trade["win"], bool)
        assert isinstance(trade["realized_pnl"], (int, float))
        assert trade["entry_price"] > 0 and trade["exit_price"] > 0
        assert trade["quantity"] > 0
        assert trade["entry_time"] is not None and trade["exit_time"] is not None


async def test_oos_trades_count_matches_window_completed_trades():
    result = await make_service().run_backtest(history_limit=160, market_data_symbol="EURUSD")

    oos = result["windows"]["out_of_sample"]
    assert "trades" not in oos
    assert "trade_returns" not in oos
    assert len(result["oos_trades"]) == oos["completed_trades"]
