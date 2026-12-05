from __future__ import annotations

from statistics import mean

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        price = closes[-1]
        center = mean(closes[-30:])
        grid_step = max(center * max(atr_pct, 0.001), center * 0.0008)
        lower_grid = center - grid_step
        upper_grid = center + grid_step

        if price <= lower_grid:
            action = "BUY"
            confidence = 0.55
        elif price >= upper_grid:
            action = "SELL"
            confidence = 0.55
        else:
            action = "HOLD"
            confidence = 0.22
        return _build_signal(
            "grid",
            action,
            confidence,
            price,
            context.atr_pct,
            "Entry at grid boundaries around fair value.",
            "Exit at opposite grid level or SL/TP.",
        )

    return CallableStrategyModule("grid", evaluate)