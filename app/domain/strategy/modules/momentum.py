from __future__ import annotations

from statistics import mean

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema, _macd
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        volumes = context.volumes
        atr_pct = context.atr_pct
        macd, signal_line = _macd(closes)
        hist = macd - signal_line
        vol_ratio = volumes[-1] / max(mean(volumes[-20:]), 1e-9)
        confidence = min(0.92, 0.35 + abs(hist) * 20 + max(0, vol_ratio - 1.0) * 0.1)
        if hist > 0 and vol_ratio > 1.1:
            action = "BUY"
        elif hist < 0 and vol_ratio > 1.1:
            action = "SELL"
        else:
            action = "HOLD"
            confidence = 0.28
        return _build_signal(
            "momentum",
            action,
            confidence,
            closes[-1],
            context.atr_pct,
            "Entry on MACD momentum and volume spike.",
            "Exit when MACD histogram flips or SL/TP.",
        )

    return CallableStrategyModule("momentum", evaluate)