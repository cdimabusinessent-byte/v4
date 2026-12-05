from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        atr_pct = context.atr_pct
        price = closes[-1]
        prev_high = max(highs[-25:-1])
        prev_low = min(lows[-25:-1])
        grabbed_liquidity_down = lows[-1] < prev_low and closes[-1] > closes[-2]
        grabbed_liquidity_up = highs[-1] > prev_high and closes[-1] < closes[-2]
        if grabbed_liquidity_down:
            action = "BUY"
            confidence = 0.68
        elif grabbed_liquidity_up:
            action = "SELL"
            confidence = 0.68
        else:
            action = "HOLD"
            confidence = 0.25
        return _build_signal(
            "smart-money-concepts",
            action,
            confidence,
            price,
            context.atr_pct,
            "Entry after liquidity grab and rejection.",
            "Exit at opposing liquidity zone or SL/TP.",
        )

    return CallableStrategyModule("smart-money-concepts", evaluate)