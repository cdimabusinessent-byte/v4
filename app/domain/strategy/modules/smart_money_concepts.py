"""Smart money concepts: a sweep, a rejection, and a displacement bar.

The setup now needs three things, not one:

1. **Sweep.** A bar takes out the 25-bar extreme.
2. **Rejection.** That bar closes back inside the range.
3. **Displacement.** The **next** bar has a real body (at least 0.4 ATR) and closes
   in the outer 40 % of its own range.

The displacement is measured on the bar after the sweep, not on the sweep bar. The
sweep bar carries the long wick that made the liquidity grab, so its close is almost
always near its edge and the close-position test almost never passes. The next bar is
the one that must show the real move.

The stop sits beyond the wick that swept, and the risk cap from
``_build_structural_signal`` limits how far that is.

Deviation from the audit plan: it also asked for an unmitigated fair-value gap
as a hard filter. That is not implemented, because the gap rule needs a
gap-detection pass this module does not have. A close beyond the prior bar adds
confidence instead. The displacement test is the hard filter.
"""

from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _build_structural_signal
from app.domain.strategy.types import StrategySignal

LOOKBACK = 25
BODY_ATR = 0.4
CLOSE_POSITION = 0.6


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        if len(closes) < LOOKBACK + 2:
            return _build_signal(
                "smart-money-concepts",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Not enough bars for a {LOOKBACK}-bar liquidity range.",
                "Wait for history.",
            )

        prev_high = max(highs[-LOOKBACK - 2:-2])
        prev_low = min(lows[-LOOKBACK - 2:-2])
        grabbed_liquidity_down = lows[-2] < prev_low and closes[-2] > closes[-3]
        grabbed_liquidity_up = highs[-2] > prev_high and closes[-2] < closes[-3]

        if grabbed_liquidity_down:
            action = "BUY"
            level = prev_low
            stop_level = lows[-2]
        elif grabbed_liquidity_up:
            action = "SELL"
            level = prev_high
            stop_level = highs[-2]
        else:
            return _build_signal(
                "smart-money-concepts",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"No sweep of the {LOOKBACK}-bar range with a close back inside.",
                "Wait for a sweep of the range followed by a rejection close.",
            )

        # Displacement: the bar after the sweep must have a body, follow through,
        # and close away from its own wick. The sweep bar is excluded: its wick is
        # what made the grab, so it can rarely pass a close-position test.
        bar_range = highs[-1] - lows[-1]
        bar_open = context.opens[-1] if context.opens else closes[-2]
        body = abs(closes[-1] - bar_open)
        close_position = (closes[-1] - lows[-1]) / bar_range if bar_range > 0 else 0.5
        if action == "BUY":
            displaced = close_position >= CLOSE_POSITION
        else:
            displaced = close_position <= 1.0 - CLOSE_POSITION
        if body < BODY_ATR * atr_abs or not displaced:
            return _build_signal(
                "smart-money-concepts",
                "HOLD",
                0.28,
                price,
                atr_pct,
                (
                    f"Sweep found, but the next bar is not a displacement bar "
                    f"(body {body / atr_abs:.2f} ATR, close at {close_position:.0%} of its range)."
                ),
                (
                    "Wait for a sweep followed by a body of at least 0.4 ATR "
                    "closing away from its wick."
                ),
            )

        confidence = 0.58 + (0.06 if body >= 0.7 * atr_abs else 0.0)
        if action == "BUY" and price > highs[-3]:
            confidence += 0.06
        if action == "SELL" and price < lows[-3]:
            confidence += 0.06

        side = "below" if action == "BUY" else "above"
        return _build_structural_signal(
            "smart-money-concepts",
            action,
            confidence,
            price,
            atr_pct,
            atr_abs,
            stop_level,
            (
                f"Sweep of {level:.5f} followed by a displacement body of {body / atr_abs:.2f} ATR "
                f"closing at {close_position:.0%} of its range; stop {side} the sweep wick."
            ),
            "Stop beyond the sweep wick; target 2R; exit if the range fails.",
        )

    return CallableStrategyModule("smart-money-concepts", evaluate)
