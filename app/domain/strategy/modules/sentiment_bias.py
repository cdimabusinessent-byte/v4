"""Manual sentiment bias as a directional filter, with a structural stop.

The bias has no price structure of its own, so the stop uses the structure the
market already made: beyond the 10-bar swing. A fixed 1 ATR stop ignored that.
"""

from __future__ import annotations

from app.config import Settings
from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _build_structural_signal
from app.domain.strategy.types import StrategySignal

SWING_BARS = 10


def create_module(settings: Settings) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        atr_pct = context.atr_pct
        price = context.price
        bias = 0.0
        if settings.news_sentiment_bias:
            try:
                bias = float(settings.news_sentiment_bias)
            except ValueError:
                bias = 0.0

        if bias > 0.25:
            action = "BUY"
            confidence = min(0.8, 0.4 + abs(bias) * 0.5)
        elif bias < -0.25:
            action = "SELL"
            confidence = min(0.8, 0.4 + abs(bias) * 0.5)
        else:
            return _build_signal(
                "sentiment-bias",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "No strong sentiment bias input.",
                "Wait for a bias beyond 0.25 in either direction.",
            )

        if len(context.highs) < SWING_BARS + 1:
            return _build_signal(
                "sentiment-bias",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Not enough bars for a 10-bar swing.",
                "Wait for history.",
            )

        atr_abs = max(atr_pct * price, price * 1e-9)
        stop_level = min(context.lows[-SWING_BARS:]) if action == "BUY" else max(context.highs[-SWING_BARS:])

        return _build_structural_signal(
            "sentiment-bias",
            action,
            confidence,
            price,
            atr_pct,
            atr_abs,
            stop_level,
            f"Sentiment bias {bias:+.2f} with price on the {'low' if action == 'BUY' else 'high'} side of the 10-bar swing.",
            "Stop beyond the 10-bar swing; target 2R; exit on sentiment fade.",
        )

    return CallableStrategyModule("sentiment-bias", evaluate)
