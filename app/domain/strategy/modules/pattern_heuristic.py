from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal
from app.domain.strategy.types import StrategySignal


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        volumes = context.volumes
        atr_pct = context.atr_pct
        returns = [((curr / prev) - 1) for prev, curr in zip(closes[-30:-1], closes[-29:]) if prev]
        drift = mean(returns) if returns else 0.0
        vol = pstdev(returns) if len(returns) > 2 else 0.0
        volume_impulse = volumes[-1] / max(mean(volumes[-20:]), 1e-9)
        pattern_score = (drift * 1000) + (volume_impulse - 1.0) - (vol * 200)

        if pattern_score > 0.45:
            action = "BUY"
        elif pattern_score < -0.45:
            action = "SELL"
        else:
            action = "HOLD"

        confidence = min(0.85, 0.3 + abs(pattern_score) * 0.4)

        return _build_signal(
            "pattern-heuristic",
            action,
            confidence,
            closes[-1],
            context.atr_pct,
            "Entry when pattern score predicts directional continuation.",
            "Exit when pattern score weakens or SL/TP.",
        )

    return CallableStrategyModule("pattern-heuristic", evaluate)