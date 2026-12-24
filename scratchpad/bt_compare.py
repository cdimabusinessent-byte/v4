import asyncio, json
from pathlib import Path
from app.config import Settings
from app.services.trading import TradingService

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"

async def run(flag):
    payload = json.loads(DATA.read_text())
    bars = payload["bars"][-1000:]
    series = {
        "opens": [float(b[1]) for b in bars],
        "highs": [float(b[2]) for b in bars],
        "lows": [float(b[3]) for b in bars],
        "closes": [float(b[4]) for b in bars],
        "volumes": [float(b[5]) for b in bars],
        "timestamps": [float(b[0]) for b in bars],
    }
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="EURUSDz",
        market_data_provider="mt5",
        candle_interval="1h",
        strategy_candle_mode="1h",
        rsi_buy_threshold=35,
        rsi_sell_threshold=65,
        trade_amount_usdt=100,
        fee_rate=0.001,
        dry_run=True,
        news_sentiment_bias="-0.6",
        signal_model_path=str(ROOT / "artifacts" / "signal_model.pkl"),
        signal_engine_shadow_mode=False,
        backtest_train_pct=60,
        backtest_validation_pct=20,
    )
    service = TradingService(settings)
    result = await service.run_backtest(
        history_limit=len(bars),
        initial_balance=1000,
        use_signal_engine=flag,
        input_series=series,
    )
    return result

async def main():
    for flag in (False, True):
        r = await run(flag)
        print(f"use_signal_engine={flag} roi={r['roi_pct']} pnl={r['net_pnl']} trades={r['completed_trades']} win={r['win_rate_pct']} dd={r['max_drawdown_pct']}", flush=True)

asyncio.run(main())
