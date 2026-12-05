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
        lookback = 40
        resistance = max(highs[-lookback:])
        support = min(lows[-lookback:])
        price = closes[-1]
        if price > resistance * 0.9997:
            action = "BUY"
            confidence = 0.65
        elif price < support * 1.0003:
            action = "SELL"
            confidence = 0.65
        else:
            action = "HOLD"
            confidence = 0.25
        return _build_signal(
            "breakout",
            action,
            confidence,
            price,
            atr_pct,
            "Entry when price breaks support/resistance zone.",
            "Exit on failed breakout or SL/TP.",
        )

    return CallableStrategyModule("breakout", evaluate)