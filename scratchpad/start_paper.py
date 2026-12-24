import asyncio
import MetaTrader5 as mt5
from decimal import Decimal
from app.services.binance import SymbolRules

from app.config import Settings
from app.database import SessionLocal, ensure_database_schema
from app.services.trading import TradingService
from app.services.strategy_configs import StrategyConfigService
from app.services.paper_ledger import PaperLedgerService
from app.services.tenancy import TenantScope


class Mt5MarketDataClient:
    async def get_exchange_info(self, symbol):
        return SymbolRules(
            symbol=symbol,
            base_asset=symbol[:3],
            quote_asset=symbol[3:],
            step_size=Decimal("0.01"),
            min_qty=Decimal("0.01"),
            min_notional=Decimal("1"),
        )

    async def get_klines(self, symbol, interval="1h", limit=200):
        mt5.initialize()
        mt5.symbol_select(symbol, True)
        tf = mt5.TIMEFRAME_H1
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, int(limit) + 1)
        out = []
        for r in rates:
            out.append(
                [
                    int(r["time"]),
                    float(r["open"]),
                    float(r["high"]),
                    float(r["low"]),
                    float(r["close"]),
                    float(r["tick_volume"]),
                ]
            )
        mt5.shutdown()
        return out


ensure_database_schema()
settings = Settings(
    database_url="sqlite:///./beacon.db",
    dry_run=True,
    market_data_provider="mt5",
    mt5_symbol="EURUSDz",
)
db = SessionLocal()
scope = TenantScope(tenant_id="local", actor_user_id=1, role="OWNER")
svc = StrategyConfigService(settings)
existing = db.query(__import__("app.models", fromlist=["StrategyConfig"]).StrategyConfig).filter_by(tenant_id="local", track="user_paper", status="active").first()
if existing is None:
    cfg = svc.create_user_paper_config(
        db, scope, name="Paper test 5", strategy_names=["breakout"], active=True
    )
    cfg_id = cfg["id"]
else:
    cfg_id = existing.id
    print("reusing config", cfg_id)
print("config", cfg_id)
ledger = PaperLedgerService()
acct = ledger.get_account_for_config(db, scope, cfg_id)
if acct is None:
    acct = ledger.create_account(db, scope, strategy_config_id=cfg_id, initial_balance=10000.0)
print("account", acct["id"] if isinstance(acct, dict) else getattr(acct, "id", None))
trading = TradingService(settings, market_data_client=Mt5MarketDataClient())
try:
    res = asyncio.run(trading.run_paper_cycle(db, scope=scope))
    print("result", res)
except Exception as e:
    print("ERROR", repr(e))
db.close()