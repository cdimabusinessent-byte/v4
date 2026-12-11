from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import (
    _build_signal,
    _build_structural_signal,
    _ema,
    _structural_levels,
    _structure_is_valid,
)
from app.domain.strategy.types import StrategySignal

# A break more than this far from the level is a chase: the structural stop is
# then so wide that the trade risks too much for a 2R target.
MAX_RISK_ATR = 2.0
# Minor swing used for a continuation stop. The broken pivot can be far away;
# the last pullback low is the level a failed break trades back through.
SWING_BARS = 5


def resolve_pivot_action(
    *,
    last_open: float,
    last_high: float,
    last_low: float,
    last_close: float,
    pivot_high: float,
    pivot_low: float,
    volume_confirmed: bool,
) -> tuple[str, float]:
    """Decide from real candle anatomy: rejection wick vs confirmed break."""
    if not volume_confirmed:
        return "HOLD", 0.22

    body = abs(last_close - last_open)
    lower_wick = min(last_open, last_close) - last_low
    upper_wick = last_high - max(last_open, last_close)

    if last_low < pivot_low:
        if last_close > pivot_low and lower_wick > body:
            # Lower wick rejects support and the close recovers: bullish reversal.
            return "BUY", 0.70
        if last_close <= pivot_low:
            # Close below support: bearish continuation.
            return "SELL", 0.67
        return "HOLD", 0.22

    if last_high > pivot_high:
        if last_close < pivot_high and upper_wick > body:
            # Upper wick rejects resistance and the close falls back: bearish reversal.
            return "SELL", 0.70
        if last_close >= pivot_high:
            # Close above resistance: bullish continuation.
            return "BUY", 0.67
        return "HOLD", 0.22

    return "HOLD", 0.22


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        volumes = context.volumes
        atr_pct = context.atr_pct

        """LuxAlgo-style confirmed pivot S/R breakout with EMA volume oscillator gate."""
        min_bars = 15 + 15 + 1
        if len(closes) < min_bars:
            return _build_signal(
                "pivot-breakout", "HOLD", 0.2, closes[-1], atr_pct,
                "Not enough bars for pivot confirmation.",
                "Wait for enough history.",
            )

        # --- volume oscillator (EMA5 vs EMA10 of tick volume, normalised) ---
        ema5 = _ema(volumes, 5)
        ema10 = _ema(volumes, 10)
        vol_osc = 100.0 * (ema5 - ema10) / max(ema10, 1e-9)

        # --- find most-recent confirmed pivot high and low ---
        # A pivot is confirmed only when right_bars candles have followed it.
        right_bars = 15
        left_bars = 15
        confirmed_end = len(highs) - right_bars  # exclusive upper bound
        confirmed_start = max(0, confirmed_end - 60)  # search window

        pivot_high: float | None = None
        pivot_low: float | None = None

        for i in range(confirmed_start, confirmed_end):
            if i < left_bars:
                continue
            window_high = highs[i - left_bars: i + right_bars + 1]
            window_low = lows[i - left_bars: i + right_bars + 1]
            if highs[i] == max(window_high):
                pivot_high = highs[i]
            if lows[i] == min(window_low):
                pivot_low = lows[i]

        if pivot_high is None or pivot_low is None:
            return _build_signal(
                "pivot-breakout", "HOLD", 0.2, closes[-1], atr_pct,
                "No confirmed pivots found in lookback window.",
                "Wait for pivot confirmation.",
            )

        price = closes[-1]
        opens = context.opens
        if opens and len(opens) >= 1:
            last_open = opens[-1]
        else:
            last_open = closes[-2] if len(closes) >= 2 else price

        action, confidence = resolve_pivot_action(
            last_open=last_open,
            last_high=highs[-1],
            last_low=lows[-1],
            last_close=closes[-1],
            pivot_high=pivot_high,
            pivot_low=pivot_low,
            volume_confirmed=vol_osc > 20.0,
        )

        if action == "HOLD":
            return _build_signal(
                "pivot-breakout",
                action,
                confidence,
                price,
                atr_pct,
                "No confirmed pivot break with volume oscillator confirmation.",
                "Wait for a pivot break plus volume.",
            )

        # Stop beyond the level that the trade is built on: the broken pivot for
        # a continuation, the rejected pivot for a reversal.
        if action == "BUY":
            if closes[-1] >= pivot_high:
                stop_level = min(lows[-SWING_BARS - 1:-1])
                entry_rule = (
                    f"Close above pivot {pivot_high:.5f}; stop below the {SWING_BARS}-bar swing low."
                )
            else:
                stop_level = min(pivot_low, min(lows[-SWING_BARS:]))
                entry_rule = f"Wick rejection at pivot {pivot_low:.5f}; stop below the rejection low."
        elif closes[-1] <= pivot_low:
            stop_level = max(highs[-SWING_BARS - 1:-1])
            entry_rule = f"Close below pivot {pivot_low:.5f}; stop above the {SWING_BARS}-bar swing high."
        else:
            stop_level = max(pivot_high, max(highs[-SWING_BARS:]))
            entry_rule = f"Wick rejection at pivot {pivot_high:.5f}; stop above the rejection high."

        if not _structure_is_valid(action, price, stop_level):
            return _build_signal(
                "pivot-breakout",
                "HOLD",
                0.25,
                price,
                atr_pct,
                "The break has already run past its structural level; there is no stop to lean on.",
                "Wait for a break that is still close to its level.",
            )

        atr_abs = max(atr_pct * price, price * 1e-9)
        stop_loss, _target = _structural_levels(action, price, stop_level, atr_abs)
        risk_atr = abs(price - stop_loss) / atr_abs
        if risk_atr > MAX_RISK_ATR:
            return _build_signal(
                "pivot-breakout",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Entry is {risk_atr:.2f} ATR from the pivot stop; that is a chase, not a break.",
                "Wait for a break close to the level, within 2 ATR of the structural stop.",
            )

        return _build_structural_signal(
            "pivot-breakout",
            action,
            confidence,
            price,
            atr_pct,
            atr_abs,
            stop_level,
            entry_rule,
            "Stop beyond the swing or pivot; target 2R; exit on a failed breakout.",
        )

    return CallableStrategyModule("pivot-breakout", evaluate)
