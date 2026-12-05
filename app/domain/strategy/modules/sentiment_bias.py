from __future__ import annotations

from app.config import Settings
from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal
from app.services.strategy_engine import StrategySignal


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
            action = "HOLD"
            confidence = 0.2

        return _build_signal(
            "sentiment-bias",
            action,
            confidence,
            price,
            context.atr_pct,
            "Entry on strong positive/negative news sentiment input.",
            "Exit on sentiment fade or SL/TP.",
        )

    return CallableStrategyModule("sentiment-bias", evaluate)