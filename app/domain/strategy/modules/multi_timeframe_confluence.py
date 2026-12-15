from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema, _safe_rsi
from app.domain.strategy.types import StrategySignal


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        price = closes[-1]
        short = _ema(closes, 20)
        mid = _ema(closes, 50)
        long = _ema(closes, 200)
        rsi = _safe_rsi(closes, period=14)

        if short > mid > long and rsi > 52:
            action = "BUY"
            confidence = 0.78
        elif short < mid < long and rsi < 48:
            action = "SELL"
            confidence = 0.78
        else:
            action = "HOLD"
            confidence = 0.3

        return _build_signal(
            "multi-timeframe-confluence",
            action,
            confidence,
            price,
            context.atr_pct,
            "Entry when short/mid/long trend and RSI agree.",
            "Exit on confluence break or SL/TP.",
        )

    return CallableStrategyModule("multi-timeframe-confluence", evaluate)