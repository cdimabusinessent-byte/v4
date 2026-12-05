from __future__ import annotations

from statistics import mean

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        volumes = context.volumes
        atr_pct = context.atr_pct
        ema_fast = _ema(closes, 5)
        ema_slow = _ema(closes, 13)
        vol_ratio = volumes[-1] / max(mean(volumes[-20:]), 1e-9)
        fast_tf_bonus = 0.1 if context.timeframe in {"1m", "5m", "15m"} else 0.0
        confidence = min(0.9, 0.3 + fast_tf_bonus + max(0, vol_ratio - 1.0) * 0.15)
        action = "BUY" if ema_fast > ema_slow else "SELL" if ema_fast < ema_slow else "HOLD"
        return _build_signal(
            "scalping",
            action,
            confidence,
            closes[-1],
            atr_pct,
            "Entry on micro EMA momentum with volume confirmation.",
            "Exit quickly on momentum loss or SL/TP.",
        )

    return CallableStrategyModule("scalping", evaluate)