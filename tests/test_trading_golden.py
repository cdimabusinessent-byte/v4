"""P4.3 golden tests: lock current TradingService behavior before any code move.

Every value here was captured from the running code on 2026-12-13 with the
fake clients in test_trading.py. During the P4.3 decomposition, a move is
correct only while these tests stay green with no value changes. Tests call
the public TradingService API, never the domain_* services directly, so the
same goldens must hold after callers switch to the domain services.
"""

import pytest

from app.config import Settings
from app.services.trading import TradingService
from test_trading import FakeBinanceClient, FakeMt5Client, AlwaysBuyEngine, AlwaysSellEngine, build_session

CLOSES16 = [100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90, 89, 88, 87, 86, 85]
RISE16 = [85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 98, 99, 100]
BT_CLOSES = [100 + ((i % 20) - 10) * 0.3 + (i * 0.02) for i in range(140)]
MT5_CLOSES180 = [100 + (i * 0.1) + ((i % 7) * 0.03) for i in range(180)]


def binance_dry_service(closes=CLOSES16, **overrides):
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        rsi_buy_threshold=35,
        rsi_sell_threshold=70,
        trade_amount_usdt=50,
        dry_run=True,
        **overrides,
    )
    return TradingService(settings, binance_client=FakeBinanceClient(closes))


def mt5_dry_service(closes=CLOSES16, **overrides):
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="GBPUSDm",
        market_data_provider="mt5",
        execution_provider="mt5",
        mt5_symbol="GBPUSDm",
        mt5_symbols="GBPUSDm,EURUSDm,USDJPYm",
        mt5_volume_lots=0.01,
        dry_run=True,
        **overrides,
    )
    return TradingService(
        settings,
        binance_client=FakeBinanceClient(closes),
        mt5_client=FakeMt5Client(closes),
    )


# ---------------------------------------------------------------- snapshot

async def test_golden_snapshot_buy_fields():
    db = build_session()
    service = binance_dry_service()
    service.strategy_engine = AlwaysBuyEngine()

    snapshot = await service.build_snapshot(db)

    assert snapshot.signal_symbol == "BTCUSDT"
    assert snapshot.symbol == "BTCUSDT"
    assert snapshot.market_data_symbol == "BTCUSDT"
    assert snapshot.execution_symbol == "BTCUSDT"
    assert snapshot.market_data_provider == "binance"
    assert snapshot.latest_price == 85.0
    assert snapshot.rsi == 0.0
    assert snapshot.position_quantity == 0.0
    assert snapshot.suggested_action == "BUY"
    assert snapshot.strategy_vote_action == "BUY"
    assert snapshot.pre_candle_close_action == "BUY"
    assert snapshot.pre_confidence_action == "BUY"
    assert snapshot.confidence == 0.9
    assert snapshot.confidence_gate_threshold == 0.5
    assert snapshot.confidence_gate_blocked is False
    assert snapshot.candle_close_gate_enabled is False
    assert snapshot.candle_close_gate_blocked is False
    assert snapshot.seconds_until_candle_close == 0
    assert snapshot.stop_loss == 84.15
    assert snapshot.take_profit == 85.85
    assert snapshot.regime == "test"
    assert snapshot.strategy_names == ["test-strategy"]
    assert snapshot.strategy_weights == {"test-strategy": 0.9}
    assert snapshot.strategy_details == []
    assert snapshot.ml_action is None
    assert snapshot.ml_probability_up is None
    assert snapshot.pro_analysis_final_action is None
    assert snapshot.pro_analysis_gate_blocked is False
    assert snapshot.pro_analysis_gate_reasons == []
    assert snapshot.pro_analysis_quality_gate_passed is True
    assert snapshot.pro_analysis_session_allowed is True
    assert snapshot.pro_analysis_rr is None
    assert snapshot.rules.base_asset == "BTC"
    assert snapshot.rules.quote_asset == "USDT"
    assert str(snapshot.rules.step_size) == "0.00000100"
    assert str(snapshot.rules.min_qty) == "0.00001000"
    assert str(snapshot.rules.min_notional) == "10.00"
    db.close()


async def test_golden_snapshot_mt5_symbol_fields():
    db = build_session()
    service = mt5_dry_service()
    service.strategy_engine = AlwaysBuyEngine()

    snapshot = await service.build_snapshot(db)

    assert snapshot.signal_symbol == "GBPUSDm"
    assert snapshot.execution_symbol == "GBPUSDm"
    assert snapshot.market_data_symbol == "GBPUSDm"
    assert snapshot.market_data_provider == "mt5"
    assert snapshot.latest_price == 85.0
    assert snapshot.suggested_action == "BUY"
    assert snapshot.stop_loss == 84.15
    assert snapshot.take_profit == 85.85
    assert snapshot.confidence == 0.9
    db.close()


# ---------------------------------------------------------------- execution

async def test_golden_run_cycle_buy_trade_dict():
    db = build_session()
    service = binance_dry_service()
    service.strategy_engine = AlwaysBuyEngine()

    result = await service.run_cycle(db)

    assert result["action"] == "BUY"
    assert result["symbol"] == "BTCUSDT"
    assert result["signal_symbol"] == "BTCUSDT"
    assert result["execution_symbol"] == "BTCUSDT"
    assert result["market_data_symbol"] == "BTCUSDT"
    assert result["market_data_provider"] == "binance"
    assert result["price"] == 85.0
    assert result["rsi"] == 0.0
    assert result["confidence"] == 0.9
    assert result["regime"] == "test"
    assert result["strategies"] == ["test-strategy"]
    assert result["strategy_vote_action"] == "BUY"
    assert result["position_quantity"] == 0.0
    assert result["stop_loss"] == 84.15
    assert result["take_profit"] == 85.85

    trade = result["trade"]
    assert trade["id"] == 1
    assert trade["side"] == "BUY"
    assert trade["signal"] if "signal" in trade else True
    assert trade["symbol"] == "BTCUSDT"
    assert trade["signal_symbol"] == "BTCUSDT"
    assert trade["execution_symbol"] == "BTCUSDT"
    assert trade["quantity"] == 0.588235
    assert trade["price"] == 85.0
    assert trade["intended_price"] == 85.0
    assert trade["fill_price"] == 85.0
    assert trade["quote_amount"] == 49.999975
    assert trade["fee_amount"] == 0.049999975
    assert trade["slippage_pct"] == 0.0
    assert trade["rsi_value"] == 0.0
    assert trade["entry_stop_loss"] == 84.15
    assert trade["entry_take_profit"] == 85.85
    assert trade["confidence"] == 0.9
    assert trade["strategy_weights"] == '{"test-strategy": 0.9}'
    assert trade["equity_before"] is None
    assert trade["equity_after"] is None
    assert trade["realized_pnl"] is None
    assert trade["realized_pnl_pct"] is None
    assert trade["outcome"] == "OPEN"
    assert trade["status"] == "SIMULATED"
    assert trade["is_dry_run"] is True
    assert trade["reconciliation_status"] == "SKIPPED"
    assert trade["broker_position_id"] is None
    assert trade["notes"] == (
        "Dry run market buy using binance market data on BTCUSDT | "
        "signal=BTCUSDT | strategies: test-strategy"
    )
    assert service.get_position_quantity(db) == 0.588235
    db.close()


async def test_golden_run_cycle_sell_trade_dict():
    db = build_session()
    service = binance_dry_service()
    service.strategy_engine = AlwaysBuyEngine()
    await service.run_cycle(db)

    service.binance = FakeBinanceClient(RISE16)
    service.strategy_engine = AlwaysSellEngine()
    result = await service.run_cycle(db)

    assert result["action"] == "SELL"
    assert result["strategy_vote_action"] == "SELL"
    assert result["pre_candle_close_action"] == "SELL"
    assert result["pre_confidence_action"] == "SELL"
    assert result["price"] == 100.0
    assert result["rsi"] == 100.0
    assert result["position_quantity"] == 0.588235
    assert result["stop_loss"] == 101.0
    assert result["take_profit"] == 99.0

    trade = result["trade"]
    assert trade["id"] == 2
    assert trade["side"] == "SELL"
    assert trade["quantity"] == 0.588235
    assert trade["price"] == 100.0
    assert trade["fill_price"] == 100.0
    assert trade["quote_amount"] == 58.823499999999996
    assert trade["fee_amount"] == 0.058823499999999994
    assert trade["realized_pnl"] == 8.71470152
    assert trade["realized_pnl_pct"] == 17.412
    assert trade["outcome"] == "PROFIT"
    assert trade["status"] == "SIMULATED"
    assert trade["is_dry_run"] is True
    assert trade["reconciliation_status"] == "SKIPPED"
    assert trade["notes"] == (
        "Dry run market sell using binance market data on BTCUSDT | "
        "signal=BTCUSDT | strategies: test-strategy"
    )
    assert service.get_position_quantity(db) == 0.0
    db.close()


async def test_golden_mt5_lot_volume_resolution():
    from decimal import Decimal

    db = build_session()
    service = mt5_dry_service()
    service.strategy_engine = AlwaysBuyEngine()
    snapshot = await service.build_snapshot(db)

    assert await service._resolve_mt5_lot_volume(snapshot) == Decimal("0.01")

    service.set_symbol_execution_volume("GBPUSDm", 0.05)
    assert await service._resolve_mt5_lot_volume(snapshot) == Decimal("0.05")
    db.close()


# ---------------------------------------------------------------- risk

async def test_golden_spread_block_response():
    db = build_session()
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="GBPUSD",
        market_data_provider="mt5",
        execution_provider="mt5",
        mt5_login=123456,
        mt5_password="demo-password",
        mt5_server="Exness-MT5Trial",
        mt5_symbol="GBPUSD",
        can_place_live_orders=True,
        live_trading_armed=True,
        environment="production",
        risk_max_spread_pips=1.0,
        dry_run=False,
    )
    service = TradingService(
        settings,
        binance_client=FakeBinanceClient(BT_CLOSES),
        mt5_client=FakeMt5Client(BT_CLOSES, spread_pips=2.5),
    )
    service.strategy_engine = AlwaysBuyEngine()

    result = await service.run_cycle(db)

    assert result["action"] == "BUY"
    assert result["trade"] is None
    assert result["execution_block"] == "Risk block: spread 2.50 pips exceeds limit 1.00 pips"
    assert result["symbol"] == "GBPUSD"
    assert result["signal_symbol"] == "GBPUSD"
    assert result["execution_symbol"] == "GBPUSD"
    assert result["market_data_provider"] == "mt5"
    assert result["price"] == 105.48
    assert result["rsi"] == 70.9
    assert result["confidence"] == 0.9
    assert result["position_quantity"] == 0.0
    assert result["stop_loss"] == 104.4252
    assert result["take_profit"] == 106.5348
    db.close()


# ---------------------------------------------------------------- symbols

def test_golden_symbol_selection_and_volumes_mt5():
    service = mt5_dry_service()

    assert service.get_available_execution_symbols() == ["GBPUSDm", "EURUSDm", "USDJPYm"]
    assert service.get_selected_execution_symbols() == ["GBPUSDm", "EURUSDm", "USDJPYm"]

    assert service.set_selected_execution_symbols(["USDJPYm", "GBPUSDm"]) == ["USDJPYm", "GBPUSDm"]
    assert service.settings.mt5_symbol == "USDJPYm"
    assert service.get_selected_execution_symbols() == ["USDJPYm", "GBPUSDm"]

    assert service.get_symbol_execution_volumes() == {
        "GBPUSDm": 0.01, "EURUSDm": 0.01, "USDJPYm": 0.01,
    }
    # Volume rounds to 2 decimals: 0.037 -> 0.04.
    assert service.set_symbol_execution_volume("EURUSDm", 0.037) == {
        "symbol": "EURUSDm", "volume_lots": 0.04,
    }
    assert service.get_symbol_execution_volumes() == {
        "GBPUSDm": 0.01, "EURUSDm": 0.04, "USDJPYm": 0.01,
    }
    # Setting the volume of the primary symbol updates the shared setting.
    assert service.set_symbol_execution_volume("USDJPYm", 0.03) == {
        "symbol": "USDJPYm", "volume_lots": 0.03,
    }
    assert service.settings.mt5_volume_lots == 0.03


def test_golden_symbol_errors():
    service = mt5_dry_service()

    with pytest.raises(ValueError, match="Unknown execution symbol\\(s\\): XXX"):
        service.set_selected_execution_symbols(["XXX"])

    with pytest.raises(ValueError, match="Select at least one execution symbol before running the bot."):
        service.set_selected_execution_symbols([])

    with pytest.raises(ValueError, match="Unknown execution symbol 'XXX'."):
        service.set_symbol_execution_volume("XXX", 0.05)

    with pytest.raises(ValueError, match="Volume must be at least 0.01 lots."):
        service.set_symbol_execution_volume("GBPUSDm", 0.001)


def test_golden_symbol_selection_binance_provider():
    service = binance_dry_service()

    assert service.get_available_execution_symbols() == ["BTCUSDT"]
    assert service.get_selected_execution_symbols() == ["BTCUSDT"]


# ---------------------------------------------------------------- reconciliation

async def test_golden_reconciliation_skipped_when_dry_run():
    db = build_session()
    service = binance_dry_service()

    result = await service.reconcile_broker_state(db)

    assert result == {"status": "skipped", "reason": "live-orders-disabled"}
    db.close()


async def test_golden_reconciliation_binance_live_response():
    db = build_session()
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        execution_provider="binance",
        binance_api_key="demo-key",
        binance_api_secret="demo-secret",
        live_trading_armed=True,
        environment="production",
        dry_run=False,
    )
    service = TradingService(
        settings,
        binance_client=FakeBinanceClient(CLOSES16, base_free="0.5", quote_free="1200.0"),
    )

    result = await service.reconcile_broker_state(db)

    assert result == {
        "status": "ok",
        "provider": "binance",
        "balances": {"BTC": "0.5", "USDT": "12"},
        "positions": [
            {"symbol": "BTCUSDT", "broker_quantity": "0.5", "journal_quantity": "0", "mismatch": False}
        ],
        "protection_watchdog": "stop-placed",
        "open_orders": [],
        "fills": [],
        "rejected_orders": [],
        "orphaned_stops": [],
    }
    db.close()


# ---------------------------------------------------------------- backtesting

async def test_golden_backtest_binance_no_trades():
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        rsi_buy_threshold=35,
        rsi_sell_threshold=65,
        trade_amount_usdt=100,
        fee_rate=0.001,
        dry_run=True,
    )
    service = TradingService(settings, binance_client=FakeBinanceClient(BT_CLOSES))

    result = await service.run_backtest(history_limit=120, initial_balance=1000)

    assert set(result.keys()) == {
        "avg_confidence", "bootstrap", "buy_signals", "candles", "completed_trades",
        "ending_equity", "estimated_transaction_costs", "execution_symbol", "fee_rate",
        "initial_balance", "interval", "latest_price", "latest_rsi", "market_data_provider",
        "market_data_symbol", "max_drawdown_pct", "monte_carlo", "net_pnl",
        "oos_equity_curve", "oos_trade_returns", "oos_trades", "open_position_quantity",
        "parameter_sensitivity", "random_seed", "roi_pct", "selected_confidence_threshold",
        "sell_signals", "signal_symbol", "simulation_assumptions", "simulation_mode",
        "strategy_mode", "symbol", "trade_amount", "trust_assessment", "walk_forward",
        "win_rate_pct", "windows", "winning_trades",
    }
    assert result["candles"] == 139  # last (forming) candle dropped, closed-candle rule
    assert result["market_data_provider"] == "binance"
    assert result["market_data_symbol"] == "BTCUSDT"
    assert result["signal_symbol"] == "BTCUSDT"
    assert result["execution_symbol"] == "BTCUSDT"
    assert result["strategy_mode"] == "adaptive-combined-10"
    assert result["simulation_mode"] == "event-driven-simulator"
    assert result["initial_balance"] == 1000
    assert result["roi_pct"] == 0.0
    assert result["avg_confidence"] == 0.0
    assert result["max_drawdown_pct"] == 0.0
    assert result["win_rate_pct"] == 0.0
    assert set(result["monte_carlo"].keys()) == {"paths", "status"}
    assert set(result["walk_forward"].keys()) == {"runs", "steps"}


async def test_golden_backtest_mt5_seeded_metrics():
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

    result = await service.run_backtest(history_limit=160, market_data_symbol="EURUSD")

    assert result["candles"] == 179  # last (forming) candle dropped, closed-candle rule
    assert result["market_data_provider"] == "mt5"
    assert result["market_data_symbol"] == "EURUSD"
    assert result["signal_symbol"] == "EURUSD"
    assert result["execution_symbol"] == "BTCUSDT"
    assert result["initial_balance"] == 1000.0
    assert result["ending_equity"] == 987.45
    assert result["net_pnl"] == -12.55
    assert result["roi_pct"] == -1.25
    assert result["win_rate_pct"] == 0.0
    assert result["winning_trades"] == 0
    assert result["completed_trades"] == 24
    assert result["buy_signals"] == 25
    assert result["sell_signals"] == 24
    assert result["avg_confidence"] == 0.9
    assert result["max_drawdown_pct"] == 1.25
    assert result["fee_rate"] == 0.001
    assert result["trade_amount"] == 50.0
    assert result["latest_price"] == 117.89
    assert result["open_position_quantity"] == 0.3862348
    assert result["random_seed"] == 77
    assert result["selected_confidence_threshold"] == 0.5
    assert result["monte_carlo"] == {
        "p50_roi_pct": -28.09, "p5_roi_pct": -28.39, "p95_roi_pct": -27.64, "paths": 200,
    }
    assert result["trust_assessment"] == {
        "monte_carlo_p5_roi_pct": -28.39,
        "oos_roi_pct": -1.25,
        "parameter_set_trusted": False,
        "walk_forward_avg_roi_pct": -1.21,
    }
    assert len(result["walk_forward"]["runs"]) == 4
    assert result["walk_forward"]["steps"] == 4
    assert set(result["bootstrap"].keys()) == {
        "mean_return_p5", "mean_return_p50", "mean_return_p95", "samples",
    }
    assert isinstance(result["parameter_sensitivity"], list)
    assert len(result["oos_equity_curve"]) == 25
    assert len(result["oos_trade_returns"]) == 24

    oos = result["windows"]["out_of_sample"]
    assert oos["candles"] == 25
    assert oos["buy_signals"] == 25
    assert oos["sell_signals"] == 24
    assert oos["completed_trades"] == 24
    assert oos["ending_equity"] == 987.45
    assert oos["avg_confidence"] == 0.9
    assert oos["equity_curve"][0] == {"equity": 999.89427676, "timestamp": 1154}
    assert oos["equity_curve"][-1]["timestamp"] == 1178


async def test_golden_portfolio_backtest_mt5_seeded():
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

    result = await service.run_portfolio_backtest(
        ["EURUSD", "GBPUSD"], history_limit=160, initial_balance=1000
    )

    assert set(result.keys()) == {
        "allocation", "common_end_timestamp", "common_start_timestamp",
        "correlation_matrix", "cost_model", "per_symbol", "portfolio_metrics",
        "symbols", "synchronized_observations",
    }
    assert result["allocation"] == "equal-weight"
    assert result["symbols"] == ["EURUSD", "GBPUSD"]
    assert result["synchronized_observations"] == 24
    assert result["common_start_timestamp"] == 1154
    assert result["common_end_timestamp"] == 1178
    assert result["correlation_matrix"] == {
        "EURUSD": {"EURUSD": 1.0, "GBPUSD": 1.0},
        "GBPUSD": {"EURUSD": 1.0, "GBPUSD": 1.0},
    }
    assert isinstance(result["per_symbol"], list)
    assert {item["symbol"] for item in result["per_symbol"]} == {"EURUSD", "GBPUSD"}
    assert isinstance(result["portfolio_metrics"], dict)
    assert isinstance(result["cost_model"], dict)
