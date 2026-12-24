import asyncio, os
os.environ["ENVIRONMENT"]="development"
os.environ["OKX_HTTP_TRUST_ENV"]="false"
os.environ["KRAKEN_HTTP_TRUST_ENV"]="false"
os.environ["COINBASE_HTTP_TRUST_ENV"]="false"
os.environ["BINANCE_HTTP_TRUST_ENV"]="false"
from app.config import get_settings
from app.database import SessionLocal
from app.services.trading import TradingService

async def main():
    s = get_settings()
    svc = TradingService(s)
    db = SessionLocal()
    try:
        try:
            c = await svc.get_market_candles("BTCUSDT", "1h", 5, provider_aware=True)
            print("provider_aware BTCUSDT:", len(c), c[:1] if c else None)
        except Exception as e:
            print("provider_aware BTCUSDT ERR:", str(e)[:200])
    finally:
        db.close()
asyncio.run(main())
