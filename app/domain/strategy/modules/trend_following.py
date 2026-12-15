"""Trend-following as a pullback setup, not an EMA cross.

A trade needs four things: an established trend (EMA stack, ADX and higher
highs/higher lows), a pullback from the recent extreme, a turn-up trigger, and a
structural stop beyond the last swing.

Note: the audit plan asked for entries within 0.5 ATR of EMA20. Measured on the
synthetic trend series, price sits a median 3.7 ATR from EMA20 (the 20-bar EMA
lags the drift), and only 1.8% of bars are inside that band. The pullback is
therefore measured from the 10-bar extreme, with a reclaim of EMA20 as a filter.
"""

from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _ema
from app.domain.strategy.regime import _adx
from app.domain.strategy.types import StrategySignal

# Pullback depth from the 10-bar extreme, in ATR.
MIN_PULLBACK_ATR = 0.75
MAX_PULLBACK_ATR = 3.0
# Trend must be this strong before a pullback is worth taking.
MIN_ADX = 22.0
# Swing window for the structural stop and for structure confirmation.
SWING_BARS = 10


def _structure_agrees(highs: list[float], lows: list[float], side: str) -> bool:
    if len(highs) < SWING_BARS * 2:
        return False
    recent_low = min(lows[-SWING_BARS:])
    prior_low = min(lows[-SWING_BARS * 2:-SWING_BARS])
    recent_high = max(highs[-SWING_BARS:])
    prior_high = max(highs[-SWING_BARS * 2:-SWING_BARS])
    if side == "up":
        return recent_low > prior_low and recent_high > prior_high
    return recent_high < prior_high and recent_low < prior_low


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    min_adx = float((parameters or {}).get("min_adx", MIN_ADX))

    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        ema_fast = _ema(closes, 20)
        ema_slow = _ema(closes, 50)
        adx, plus_di, minus_di = _adx(highs, lows, closes)

        side = "none"
        if ema_fast > ema_slow and plus_di > minus_di:
            side = "up"
        elif ema_fast < ema_slow and minus_di > plus_di:
            side = "down"

        if side == "none" or adx < min_adx:
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"No established trend (ADX {adx:.1f} < {min_adx:g} or flat EMA stack).",
                f"Wait for a trend with ADX at least {min_adx:g} and an aligned EMA stack.",
            )

        if not _structure_agrees(highs, lows, side):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Trend lacks higher highs/higher lows (or lower lows/lower highs).",
                "Wait for swing structure to confirm the trend.",
            )

        if side == "up":
            depth_atr = (max(highs[-SWING_BARS:]) - price) / atr_abs
        else:
            depth_atr = (price - min(lows[-SWING_BARS:])) / atr_abs

        if not (MIN_PULLBACK_ATR <= depth_atr <= MAX_PULLBACK_ATR):
            reason = (
                f"Pullback depth {depth_atr:.2f} ATR is outside "
                f"{MIN_PULLBACK_ATR}-{MAX_PULLBACK_ATR} ATR."
            )
            return _build_signal(
                "trend-following",
                "HOLD",
                0.25,
                price,
                atr_pct,
                reason,
                "Wait for a controlled pullback, then a turn back with the trend.",
            )

        # The pullback must not have broken the trend: price stays on the trend
        # side of EMA20 and the last bar turns back in the trend direction.
        if side == "up":
            reclaimed = price > ema_fast
            turn = closes[-1] > closes[-2] and closes[-1] > highs[-2]
        else:
            reclaimed = price < ema_fast
            turn = closes[-1] < closes[-2] and closes[-1] < lows[-2]

        if not (reclaimed and turn):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.3,
                price,
                atr_pct,
                "Pullback has no turn-back trigger yet (EMA20 reclaim and bar break).",
                "Enter on the first bar that reclaims EMA20 and breaks the prior bar.",
            )

        strength = min(1.0, (adx - min_adx) / 20.0)
        depth_quality = 1.0 - min(1.0, abs(depth_atr - 1.25) / 1.75)
        confidence = 0.45 + (0.25 * strength) + (0.2 * depth_quality)

        if side == "up":
            stop_loss = min(lows[-SWING_BARS:]) - (0.5 * atr_abs)
            risk = max(price - stop_loss, atr_abs * 0.25)
            take_profit = price + (2.0 * risk)
            action = "BUY"
        else:
            stop_loss = max(highs[-SWING_BARS:]) + (0.5 * atr_abs)
            risk = max(stop_loss - price, atr_abs * 0.25)
            take_profit = price - (2.0 * risk)
            action = "SELL"

        return StrategySignal(
            name="trend-following",
            action=action,
            confidence=round(max(0.0, min(0.99, confidence)), 4),
            entry_price=round(price, 5),
            stop_loss=round(stop_loss, 5),
            take_profit=round(take_profit, 5),
            entry_rule=(
                f"{depth_atr:.2f} ATR pullback in a {side} trend (ADX {adx:.1f}), "
                "EMA20 reclaimed, prior bar broken."
            ),
            exit_rule="Stop beyond the last swing; target 2R; exit on trend break.",
        )

    return CallableStrategyModule("trend-following", evaluate)
