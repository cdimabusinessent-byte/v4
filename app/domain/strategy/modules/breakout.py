"""Breakout: N-bar Donchian level, ATR buffer, volume z-score and a retest.

The old rule fired when price was within 3 ticks of the 40-bar extreme. That is
a touch, not a break, and it fired in quiet markets. The new rule needs a close
beyond the level by an ATR buffer, a volume z-score above 1, and a volatility
percentile under 90 so a blow-off top is not bought.
"""

from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import (
    FALSE_BREAK_BARS,
    _atr_pct,
    _build_signal,
    _ema,
    _false_break,
)
from app.domain.strategy.types import StrategySignal

LOOKBACK = 40
ATR_BUFFER = 0.1
MIN_VOLUME_Z = 1.0
MAX_VOLATILITY_PERCENTILE = 90.0
RETEST_BARS = 5


def _volume_z(volumes: list[float]) -> float:
    window = volumes[-20:]
    if len(window) < 2:
        return 0.0
    deviation = pstdev(window)
    if deviation <= 0:
        return 0.0
    return (volumes[-1] - mean(window)) / deviation


def _volatility_percentile(highs: list[float], lows: list[float], closes: list[float]) -> float:
    # Measure the market before the break: the break bar itself always has a
    # large range, so including it would reject every real breakout.
    history = [
        _atr_pct(highs[: index + 1], lows[: index + 1], closes[: index + 1])
        for index in range(max(15, len(closes) - 60), len(closes) - 1)
    ]
    if not history:
        return 50.0
    current = history[-1]
    return 100.0 * sum(1 for value in history if value <= current) / len(history)


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    lookback = int((parameters or {}).get("lookback", LOOKBACK))
    min_volume_z = float((parameters or {}).get("min_volume_z", MIN_VOLUME_Z))

    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        volumes = context.volumes
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        if len(closes) < lookback + RETEST_BARS + 2:
            return _build_signal(
                "breakout",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Not enough bars for a {lookback}-bar Donchian level.",
                "Wait for history.",
            )

        # Exclude the current bar: the level must exist before the break.
        upper = max(highs[-lookback - 1:-1])
        lower = min(lows[-lookback - 1:-1])
        buffer = ATR_BUFFER * atr_abs
        volume_z = _volume_z(volumes)
        volatility_pct = _volatility_percentile(highs, lows, closes)

        if volatility_pct > MAX_VOLATILITY_PERCENTILE:
            return _build_signal(
                "breakout",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Volatility percentile {volatility_pct:.0f} is above 90; skip blow-off breaks.",
                "Wait for volatility to normalise.",
            )

        if volume_z < min_volume_z:
            return _build_signal(
                "breakout",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Volume z-score {volume_z:.2f} is below {min_volume_z:g}; a break without volume is noise.",
                "Wait for volume confirmation.",
            )

        if price > upper + buffer:
            action = "BUY"
            level = upper
        elif price < lower - buffer:
            action = "SELL"
            level = lower
        else:
            distance = max(upper - price, price - lower) / atr_abs
            return _build_signal(
                "breakout",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"No close beyond the Donchian level plus a 0.1 ATR buffer ({distance:.2f} ATR away).",
                "Wait for a close beyond the level, not a touch.",
            )

        # Point 3 guard: reject a false break (a close back inside the level).
        if _false_break(closes, level, action):
            return _build_signal(
                "breakout",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"False break: price closed back inside the {level:.5f} level within {FALSE_BREAK_BARS} bars.",
                "Wait for a break that holds.",
            )

        # A retest means price already traded back to the level after the break.
        retested = any(
            (low <= level + buffer) if action == "BUY" else (high >= level - buffer)
            for low, high in zip(lows[-RETEST_BARS:], highs[-RETEST_BARS:])
        )
        confidence = 0.5 + (0.2 * min(1.0, volume_z / 2.0)) + (0.1 if retested else 0.0)

        return _build_signal(
            "breakout",
            action,
            min(0.9, confidence),
            price,
            atr_pct,
            (
                f"Close beyond the {lookback}-bar Donchian level plus 0.1 ATR, "
                f"volume z {volume_z:.2f}{', retested' if retested else ''}"
                "."
            ),
            "Exit on a close back inside the level or SL/TP.",
        )

    return CallableStrategyModule("breakout", evaluate)
