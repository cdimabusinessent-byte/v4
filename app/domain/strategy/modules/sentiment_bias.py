"""Manual sentiment bias as a setup: direction from the bias, structure as filter.

The old rule took the bias and voted with it, whatever the price did. Now the
bias gives the direction and the market must agree:

- BUY needs price above the 50-bar EMA and the last bar closing up;
- SELL needs price below it and the last bar closing down.

The stop sits beyond the 10-bar swing, and the ATR risk cap applies.

The audit's other option was a real timestamped sentiment feed. There is no such
feed in this workspace, so the manual bias stays as a research input and is
filtered by structure instead.
"""

from __future__ import annotations

from app.config import Settings
from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _build_structural_signal, _ema
from app.domain.strategy.types import StrategySignal

SWING_BARS = 10
MIN_BIAS = 0.25


def create_module(settings: Settings, parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    min_bias = float((parameters or {}).get("min_bias", MIN_BIAS))
    # A bias stored in the config parameters overrides the global setting.
    # Zero (or missing) falls back to the settings value.
    configured_bias = (parameters or {}).get("bias", None)

    def evaluate(context: StrategyContext) -> StrategySignal:
        atr_pct = context.atr_pct
        price = context.price
        closes = context.closes
        bias = 0.0
        source = "manual"
        macro_enabled = bool(getattr(settings, "macro_bias_enabled", False))
        try:
            from app.services.news_bias import get_cached_bias

            _cached = get_cached_bias(getattr(context, "tenant_id", None))
        except Exception:
            _cached = None
        if _cached is not None:
            try:
                bias = float(_cached)
                source = "ai-news"
            except Exception:
                pass
        elif bool(getattr(settings, "macro_bias_enabled", False)) and getattr(context, "macro_bias_available", False):
            source = "macro"
            if not getattr(context, "macro_bias_allowed", True):
                return _build_signal(
                    "sentiment-bias",
                    "HOLD",
                    0.2,
                    price,
                    atr_pct,
                    "FOMC stand-aside window: macro bias is muted.",
                    "Wait for the FOMC window to pass.",
                )
            weight = float(getattr(settings, "macro_bias_weight", 1.0) or 1.0)
            bias = float(getattr(context, "macro_bias", 0.0) or 0.0) * weight
        elif configured_bias is not None:
            try:
                bias = float(configured_bias)
                source = "config"
            except (ValueError, TypeError):
                bias = 0.0
                if settings.news_sentiment_bias:
                    try:
                        bias = float(settings.news_sentiment_bias)
                    except ValueError:
                        bias = 0.0
        elif settings.news_sentiment_bias:
            try:
                bias = float(settings.news_sentiment_bias)
            except ValueError:
                bias = 0.0

        if bias > min_bias:
            action = "BUY"
        elif bias < -min_bias:
            action = "SELL"
        else:
            return _build_signal(
                "sentiment-bias",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"No strong {source} bias input.",
                f"Wait for a bias beyond {min_bias:g} in either direction.",
            )

        if len(closes) < SWING_BARS + 2 or len(closes) < 50:
            return _build_signal(
                "sentiment-bias",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Not enough bars for a 50-bar EMA and a 10-bar swing.",
                "Wait for history.",
            )

        ema_slow = _ema(closes, 50)
        structure_agrees = (
            price > ema_slow and closes[-1] > closes[-2]
            if action == "BUY"
            else price < ema_slow and closes[-1] < closes[-2]
        )
        if not structure_agrees:
            return _build_signal(
                "sentiment-bias",
                "HOLD",
                0.25,
                price,
                atr_pct,
                (
                    f"Bias says {action}, but price is on the wrong side of the 50-bar EMA "
                    "or the last bar does not follow through."
                ),
                "Wait for the bias and the price structure to agree.",
            )

        confidence = min(0.8, 0.4 + abs(bias) * 0.5)
        mean_20 = sum(closes[-20:]) / 20.0
        if (action == "BUY" and price > mean_20) or (action == "SELL" and price < mean_20):
            confidence = min(0.85, confidence + 0.05)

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
            f"Sentiment bias {bias:+.2f} ({source}) with price beyond the 50-bar EMA and the last bar following through.",
            "Stop beyond the 10-bar swing; target 2R; exit on sentiment fade or EMA loss.",
        )

    return CallableStrategyModule("sentiment-bias", evaluate)
