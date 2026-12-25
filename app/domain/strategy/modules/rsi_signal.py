"""RSI signal strategy: trades the RSI extremes that proved accurate.

The sweep on EURUSDz H1 showed that RSI signals only pay off when the RSI is
deep in extreme territory (below 25 for longs, above 75 for shorts) AND
volatility is above its median. This module fires only on that subset and
uses a tight stop (about half an ATR) with a target near one and a half
ATRs, matching the measured favourable and adverse excursions.
"""

from __future__ import annotations

import statistics

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema, _round_rr_levels
from app.domain.strategy.types import StrategySignal

RSI_LONG_THRESHOLD = 25.0
RSI_SHORT_THRESHOLD = 75.0
VOLATILITY_LOOKBACK = 50
MIN_VOLATILITY_RATIO = 1.0
SL_ATR = 1.0
TP_ATR = 2.0


def create_module(
    parameters: dict[str, float] | None = None,
    *,
    name: str = "rsi-signal",
    defaults: dict[str, float] | None = None,
) -> CallableStrategyModule:
    defaults = defaults or {}
    long_threshold = float((parameters or {}).get("rsi_long_threshold", defaults.get("rsi_long_threshold", RSI_LONG_THRESHOLD)))
    short_threshold = float((parameters or {}).get("rsi_short_threshold", defaults.get("rsi_short_threshold", RSI_SHORT_THRESHOLD)))
    lookback = int((parameters or {}).get("atr_lookback", defaults.get("atr_lookback", VOLATILITY_LOOKBACK)))
    min_ratio = float((parameters or {}).get("min_volatility_ratio", defaults.get("min_volatility_ratio", MIN_VOLATILITY_RATIO)))
    sl_atr = float((parameters or {}).get("sl_atr", defaults.get("sl_atr", SL_ATR)))
    tp_atr = float((parameters or {}).get("tp_atr", defaults.get("tp_atr", TP_ATR)))
    long_only = bool((parameters or {}).get("long_only", defaults.get("long_only", 0.0)))
    trend_ema_period = int((parameters or {}).get("trend_ema_period", defaults.get("trend_ema_period", 0.0)))

    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        atr_pct = context.atr_pct
        price = context.price

        min_bars = max(20, trend_ema_period if trend_ema_period > 0 else 0)
        if len(closes) < min_bars:
            return StrategySignal(
                name=name,
                action="HOLD",
                confidence=0.2,
                entry_price=round(price, 5),
                stop_loss=None,
                take_profit=None,
                entry_rule="Not enough bars for RSI.",
                exit_rule="Wait for history.",
            )

        period = 14
        gains = 0.0
        losses = 0.0
        for i in range(len(closes) - period, len(closes)):
            diff = closes[i] - closes[i - 1]
            if diff > 0:
                gains += diff
            else:
                losses += abs(diff)
        avg_gain = gains / period
        avg_loss = losses / period
        if avg_loss == 0:
            rsi = 100.0
        else:
            rsi = 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))

        recent = []
        for j in range(max(14, len(closes) - lookback), len(closes)):
            recent.append(_atr_pct(highs[: j + 1], lows[: j + 1], closes[: j + 1]))
        median_recent = statistics.median(recent) if len(recent) >= 5 else None
        if median_recent is not None and atr_pct < median_recent * min_ratio:
            return StrategySignal(
                name=name,
                action="HOLD",
                confidence=0.2,
                entry_price=round(price, 5),
                stop_loss=None,
                take_profit=None,
                entry_rule=(
                    f"ATR {atr_pct:.5f} is below {min_ratio:g}x the recent median "
                    f"{median_recent:.5f}."
                ),
                exit_rule="Wait for a more volatile session.",
            )

        action = None
        if rsi < long_threshold:
            action = "BUY"
        elif rsi > short_threshold:
            action = "SELL"

        # Side mode: long-only pairs never short.
        if action == "SELL" and long_only:
            action = None

        # Trend EMA gate: only trade in the direction of the slow EMA.
        if action is not None and trend_ema_period > 0:
            ema_value = _ema(closes, trend_ema_period)
            if action == "BUY" and not (price > ema_value):
                action = None
            elif action == "SELL" and not (price < ema_value):
                action = None

        if action is None:
            return StrategySignal(
                name=name,
                action="HOLD",
                confidence=0.25,
                entry_price=round(price, 5),
                stop_loss=None,
                take_profit=None,
                entry_rule=f"RSI {rsi:.1f} is between {long_threshold:g} and {short_threshold:g}.",
                exit_rule="Wait for an RSI extreme.",
            )

        if action == "BUY":
            conf = (long_threshold - rsi) / long_threshold
        else:
            conf = (rsi - short_threshold) / (100.0 - short_threshold)
        confidence = max(0.45, min(0.95, conf))

        atr_abs = max(atr_pct * price, 1e-12)
        if action == "BUY":
            stop_loss = price - sl_atr * atr_abs
            take_profit = price + tp_atr * atr_abs
        else:
            stop_loss = price + sl_atr * atr_abs
            take_profit = price - tp_atr * atr_abs
        stop_loss, take_profit = _round_rr_levels(action, stop_loss, take_profit)

        return StrategySignal(
            name=name,
            action=action,
            confidence=round(confidence, 4),
            entry_price=round(price, 5),
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_rule=f"RSI {rsi:.1f} extreme with ATR {atr_pct:.5f} above floor.",
            exit_rule=f"Stop {sl_atr:g} ATR, target {tp_atr:g} ATR.",
        )

    return CallableStrategyModule(name, evaluate)


# Per-pair tuned defaults. The variant modules are thin wrappers around
# create_module; this registry lets the engine build them from one factory.
RSI_PAIR_DEFAULTS: dict[str, dict[str, float]] = {
    "rsi-signal": {
        "rsi_long_threshold": 20.0,
        "rsi_short_threshold": 70.0,
        "atr_lookback": 80.0,
        "min_volatility_ratio": 1.2,
        "sl_atr": 1.0,
        "tp_atr": 2.0,
    },
    "rsi-signal-gbpusdz": {
        "rsi_long_threshold": 20.0,
        "rsi_short_threshold": 80.0,
        "atr_lookback": 50.0,
        "min_volatility_ratio": 1.2,
        "sl_atr": 1.0,
        "tp_atr": 2.0,
    },
    "rsi-signal-usdjpyz": {
        "rsi_long_threshold": 30.0,
        "rsi_short_threshold": 70.0,
        "atr_lookback": 50.0,
        "min_volatility_ratio": 1.2,
        "sl_atr": 2.0,
        "tp_atr": 2.0,
        "long_only": 1.0,
        "trend_ema_period": 200.0,
    },
    "rsi-signal-audusdz": {
        "rsi_long_threshold": 25.0,
        "rsi_short_threshold": 75.0,
        "atr_lookback": 50.0,
        "min_volatility_ratio": 1.0,
        "sl_atr": 1.0,
        "tp_atr": 2.0,
    },
    "rsi-signal-usdcadz": {
        "rsi_long_threshold": 25.0,
        "rsi_short_threshold": 70.0,
        "atr_lookback": 50.0,
        "min_volatility_ratio": 0.8,
        "sl_atr": 1.0,
        "tp_atr": 2.0,
    },
    "rsi-signal-nzdusdz": {
        "rsi_long_threshold": 25.0,
        "rsi_short_threshold": 70.0,
        "atr_lookback": 30.0,
        "min_volatility_ratio": 0.8,
        "sl_atr": 1.0,
        "tp_atr": 2.0,
    },
    "rsi-signal-usdchfz": {
        "rsi_long_threshold": 30.0,
        "rsi_short_threshold": 70.0,
        "atr_lookback": 80.0,
        "min_volatility_ratio": 1.2,
        "sl_atr": 2.0,
        "tp_atr": 2.0,
        "long_only": 0.0,
        "trend_ema_period": 200.0,
    },
}


def create_rsi_variant(name: str, parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    """Build one named RSI variant from the shared factory."""
    return create_module(parameters, name=name, defaults=RSI_PAIR_DEFAULTS.get(name, {}))
