from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema, _safe_rsi
from app.domain.strategy.types import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        ema_fast = _ema(closes, 20)
        ema_slow = _ema(closes, 50)
        trend_strength = abs(ema_fast - ema_slow) / max(closes[-1], 1e-9)
        # A cross without separation is noise. Require one ATR of gap before
        # taking a side, so a flat market produces HOLD instead of a coin flip.
        if trend_strength < (atr_pct * 1.0):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                closes[-1],
                atr_pct,
                "No EMA20/EMA50 separation relative to ATR; no trend view.",
                "Wait for separation of at least 0.5 ATR.",
            )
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