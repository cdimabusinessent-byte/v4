import asyncio

from app.config import Settings
from app.database import SessionLocal, ensure_database_schema
from app.models import StrategyConfig, Trade
from app.services.trading import TradingService
from app.services.mt5 import Mt5TradingClient
from app.domain.strategy.engine import StrategyEngine

_original_eval = StrategyEngine.evaluate

def _patched_eval(self, series, timeframe, **kwargs):
    dec = _original_eval(self, series, timeframe, **kwargs)
    print("ENGINE_DECISION:", {
        "action": dec.action,
        "regime": dec.regime,
        "confidence": dec.confidence,
        "strategy_vote": dec.strategy_vote_action if hasattr(dec, "strategy_vote_action") else None,
        "block_reason": getattr(dec, "block_reason", None),
        "ev_bps": getattr(dec, "ev_bps", None),
        "p_hit": getattr(dec, "p_hit", None),
        "rr": getattr(dec, "reward_risk_ratio", None),
        "strategies": [s.name for s in (dec.all_strategies or [])],
        "directional": [s.name for s in (dec.all_strategies or []) if getattr(s, "action", None) in ("BUY","SELL")],
        "strategy_actions": {s.name: getattr(s, "action", None) for s in (dec.all_strategies or [])},
        "strategy_confidences": {s.name: getattr(s, "confidence", None) for s in (dec.all_strategies or [])},
        "strategy_reasons": {s.name: getattr(s, "entry_rule", None) for s in (dec.all_strategies or [])},
    })
    return dec

StrategyEngine.evaluate = _patched_eval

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

async def main():
    db = SessionLocal()
    try:
        cfg_id = active_config_id(db)
        print("active_config_id:", cfg_id)
        from app.services.tenancy import TenantScope
        scope = TenantScope(tenant_id="local", actor_user_id=1, role="OWNER")
        res = await trading.run_paper_cycle(db, scope=scope)
        print("RESULT_ACTION:", res.get("action"))
        print("RESULT_BLOCK:", res.get("execution_block"))
        closed = db.query(Trade).filter_by(strategy_config_id=cfg_id, is_dry_run=True, status="CLOSED").count() if cfg_id else 0
        print("closed:", closed)
    finally:
        db.close()

asyncio.run(main())