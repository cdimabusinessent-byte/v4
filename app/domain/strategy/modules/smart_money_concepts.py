"""Smart money concepts: a liquidity grab and rejection, with a structural stop.

The stop sits beyond the wick that grabbed the liquidity, not at a fixed ATR.
That wick is the reason for the trade: if price trades back through it, the
rejection failed and the setup is invalid.
"""

from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _build_structural_signal
from app.domain.strategy.types import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        if len(closes) < 26:
            return _build_signal(
                "smart-money-concepts",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Not enough bars for a 25-bar liquidity range.",
                "Wait for history.",
            )

        prev_high = max(highs[-25:-1])
        prev_low = min(lows[-25:-1])
        grabbed_liquidity_down = lows[-1] < prev_low and closes[-1] > closes[-2]
        grabbed_liquidity_up = highs[-1] > prev_high and closes[-1] < closes[-2]

        if grabbed_liquidity_down:
            action = "BUY"
            confidence = 0.68
            stop_level = lows[-1]
            entry_rule = f"Liquidity grab below {prev_low:.5f} rejected by the close; stop below the grab wick."
        elif grabbed_liquidity_up:
            action = "SELL"
            confidence = 0.68
            stop_level = highs[-1]
            entry_rule = f"Liquidity grab above {prev_high:.5f} rejected by the close; stop above the grab wick."
        else:
            return _build_signal(
                "smart-money-concepts",
                "HOLD",
                0.25,
                price,
                atr_pct,
                "No liquidity grab: neither the 25-bar high nor low was swept and rejected.",
                "Wait for a sweep of the 25-bar range followed by a rejection close.",
            )

        return _build_structural_signal(
            "smart-money-concepts",
            action,
            confidence,
            price,
            atr_pct,
            atr_abs,
            stop_level,
            entry_rule,
            "Stop beyond the grab wick; target 2R; exit if the 25-bar range fails.",
        )

    return CallableStrategyModule("smart-money-concepts", evaluate)
