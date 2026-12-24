import asyncio, random
from app.config import Settings
from app.services.trading import TradingService
from tests.test_trading import FakeBinanceClient

random.seed(42)
closes = [100.0]
for i in range(399):
    closes.append(closes[-1] * (1 + random.gauss(0.0002, 0.005)))

async def main():
    for flag in (False, True):
        settings = Settings(
            database_url="sqlite:///:memory:",
            trading_symbol="BTCUSDT",
            market_data_provider="binance",
            rsi_buy_threshold=35,
            rsi_sell_threshold=65,
            trade_amount_usdt=100,
            fee_rate=0.001,
            dry_run=True,
            signal_model_path="./artifacts/signal_model.pkl",
        )
        service = TradingService(settings, binance_client=FakeBinanceClient(closes))
        result = await service.run_backtest(history_limit=380, initial_balance=1000, use_signal_engine=flag)
        print(f"use_signal_engine={flag}")
        print(f"  roi_pct={result['roi_pct']} net_pnl={result['net_pnl']} completed_trades={result['completed_trades']} win_rate={result['win_rate_pct']} max_dd={result['max_drawdown_pct']}")

asyncio.run(main())
