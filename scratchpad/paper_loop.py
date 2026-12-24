import asyncio
from datetime import datetime

from app.config import Settings
from app.database import SessionLocal, ensure_database_schema
from app.models import StrategyConfig, Trade
from app.services.trading import TradingService
from app.services.mt5 import Mt5TradingClient

_original_connect = Mt5TradingClient._connect

def _patched_connect(self):
    import MetaTrader5 as mt5

    if not mt5.initialize():
        code, message = mt5.last_error()
        raise RuntimeError(f"MT5 initialize failed ({code}): {message}")
    return mt5

Mt5TradingClient._connect = _patched_connect

ensure_database_schema()
settings = Settings(
    database_url="sqlite:///./beacon.db",
    dry_run=True,
    market_data_provider="mt5",
    mt5_symbol="EURUSDz",
    mt5_terminal_path="",
    news_sentiment_bias="-0.6",
)
trading = TradingService(settings)


def active_config_id(db):
    cfg = db.query(StrategyConfig).filter_by(
        tenant_id="local", track="user_paper", status="active"
    ).first()
    return cfg.id if cfg else None


async def one_cycle():
    db = SessionLocal()
    try:
        cfg_id = active_config_id(db)
        if cfg_id is None:
            return None, "no active paper config"
        scope = None
        from app.services.tenancy import TenantScope

        scope = TenantScope(tenant_id="local", actor_user_id=1, role="OWNER")
        res = await trading.run_paper_cycle(db, scope=scope)
        closed = (
            db.query(Trade)
            .filter_by(strategy_config_id=cfg_id, is_dry_run=True, status="CLOSED")
            .count()
        )
        return closed, res.get("action")
    finally:
        db.close()


async def main():
    target = 30
    while True:
        try:
            closed, action = await one_cycle()
            print(f"{datetime.now().isoformat()} closed={closed} action={action}", flush=True)
            if closed is not None and closed >= target:
                print("Reached 30 closed trades. Stopping.", flush=True)
                break
        except Exception as exc:
            print(f"{datetime.now().isoformat()} ERROR {exc!r}", flush=True)
        await asyncio.sleep(30)


asyncio.run(main())
PY