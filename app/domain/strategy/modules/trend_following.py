from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema, _safe_rsi
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        ema_fast = _ema(closes, 20)
        ema_slow = _ema(closes, 50)
        trend_strength = abs(ema_fast - ema_slow) / max(closes[-1], 1e-9)
        confidence = min(0.95, 0.35 + (trend_strength * 90))
        action = "BUY" if ema_fast > ema_slow else "SELL" if ema_fast < ema_slow else "HOLD"
        return _build_signal(
            "trend-following",
            action,
            confidence,
            closes[-1],
            atr_pct,
            "Entry on EMA20/EMA50 direction alignment.",
            "Exit on opposite EMA crossover or SL/TP.",
        )

    return CallableStrategyModule("trend-following", evaluate)