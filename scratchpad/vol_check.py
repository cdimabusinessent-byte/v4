import asyncio
from app.config import Settings
from app.services.mt5 import Mt5TradingClient

def _patched(self):
    import MetaTrader5 as mt5
    if not mt5.initialize():
        code, message = mt5.last_error()
        raise RuntimeError(f"MT5 init failed ({code}): {message}")
    return mt5
Mt5TradingClient._connect = _patched

async def main():
    settings = Settings(market_data_provider='mt5', mt5_symbol='EURUSDz', mt5_terminal_path='')
    c = Mt5TradingClient(settings)
    k = await c.get_klines(symbol='EURUSDz', interval='1h', limit=10)
    print('type:', type(k), 'len:', len(k))
    import pprint
    pprint.pprint(k[0])
    print('last 3:', k[-3:])

asyncio.run(main())