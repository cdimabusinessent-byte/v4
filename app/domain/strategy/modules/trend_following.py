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
from app.domain.strategy.modules.utils import _build_signal, _ema, _round_rr_levels
from app.domain.strategy.regime import _adx
from app.domain.strategy.types import StrategySignal

# BUY pullback depth from the 10-bar extreme, in ATR. Reverted the overfit
# 1.25 floor after pooled 3-window analysis: depth bins are noisy and 1.25-1.5
# was the worst bin (-0.077%). Keep the original 0.75 floor (shallow <0.75 loses).
BUY_DEPTH_MIN = 0.75
BUY_DEPTH_MAX = 3.0
# Trend must be this strong before a pullback is worth taking.
MIN_ADX = 25.0
# BUY works best in moderate trends (ADX 25-35); extreme trends reverse.
BUY_ADX_MIN = 25.0
BUY_ADX_MAX = 35.0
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
        volumes = context.volumes
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        ema_fast = _ema(closes, 20)
        ema_slow = _ema(closes, 50)
        adx, plus_di, minus_di = _adx(highs, lows, closes)

        # Choppy-market skip (plan point 2). The engine uses one classifier;
        # this module only reads its fields. No trend-side means no trade.
        # Balanced is kept when the engine eligibility rule allows it with a
        # confirmed trend side: W0/W1/W2 measurement showed skipping balanced
        # removed every trend-following entry (0 trades), so it over-filtered.
        regime_label = getattr(context, "regime_label", None)
        regime_trend_side = getattr(context, "regime_trend_side", None)
        if regime_label in {"range", "transitional"} or regime_trend_side == "none":
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Choppy market ({regime_label or 'unknown'} regime, trend side {regime_trend_side or 'unknown'}); trend-following skipped.",
                "Wait for a trend regime with a confirmed trend side.",
            )

        # Regime gate: skip high-volatility periods. Measured on 3 windows
        # of EURUSDz H1: balanced-regime BUY trades in high volatility
        # (atr percentile > 75) averaged -0.0845% vs +0.0680%/+0.1100%
        # in normal volatility. High volatility is a losing environment for
        # this setup, so stay flat there.
        if getattr(context, "regime_volatility", None) == "high":
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"High volatility regime (ADX {adx:.1f}); trend-following skipped.",
                "Wait for a normal-volatility trend.",
            )

        # Market-level filter: skip large 500-bar drift periods. Measured on
        # 3 windows of EURUSDz H1: BUY in periods with |500-bar drift|
        # >= 2% averaged negative in every window (W0 -0.0755%,
        # W1 -0.0641% to -0.4915%, W2 -0.1908%). Moderate drift (1-2%)
        # is where pullbacks pay. Stay flat in strong-drift periods.
        if len(closes) > 500:
            base = closes[-501]
            drift_500 = (closes[-1] / base) - 1.0 if base else 0.0
            if abs(drift_500) >= 0.02:
                return _build_signal(
                    "trend-following",
                    "HOLD",
                    0.2,
                    price,
                    atr_pct,
                    f"Strong 500-bar drift ({drift_500*100:+.2f}%); trend-following skipped.",
                    "Wait for a moderate 500-bar drift (under 2%).",
                )

        # EMA20 slope over the last 5 bars: the trend must be moving, not just
        # crossed. A flat EMA20 means the drift has stalled.
        if len(closes) > 25:
            ema_fast_prev = _ema(closes[:-5], 20)
            slope_up = ema_fast > ema_fast_prev
            slope_down = ema_fast < ema_fast_prev
        else:
            slope_up = True
            slope_down = True

        side = "none"
        if ema_fast > ema_slow and plus_di > minus_di and slope_up:
            side = "up"
        elif ema_fast < ema_slow and minus_di > plus_di and slope_down:
            side = "down"

        # Higher-timeframe filter (plan point 2). A 4H/1D EMA stack on the
        # opposite side blocks the entry. A neutral or missing higher-timeframe
        # read is allowed (neutral-allowed variant).
        htf_trend = str(getattr(context, "htf_trend", "none") or "none").lower()
        if (side == "up" and htf_trend == "down") or (side == "down" and htf_trend == "up"):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Higher-timeframe trend is {htf_trend}; {side} side blocked.",
                "Wait for the 4H and 1D EMA stacks to agree with the entry side.",
            )


        # SELL side removed: consistently negative across all 3 windows.
        # Trend-following is now long-only. Down-trends produce HOLD.
        if side == "down":
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Down-trend: SELL side disabled (consistently negative).",
                "Trend-following is long-only; no short entries.",
            )

        # BUY: only moderate trends (measured sweet spot ADX 25-35).
        if side == "up" and (adx < BUY_ADX_MIN or adx > BUY_ADX_MAX):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"ADX {adx:.1f} outside BUY band {BUY_ADX_MIN:g}-{BUY_ADX_MAX:g}.",
                f"Wait for a moderate trend (ADX {BUY_ADX_MIN:g}-{BUY_ADX_MAX:g}).",
            )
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

        depth_atr = (max(highs[-SWING_BARS:]) - price) / atr_abs

        # No RSI filter on the BUY side: pooled 3-window analysis showed no RSI
        # bin is consistently positive, so the bound overfit.
        if not (BUY_DEPTH_MIN <= depth_atr <= BUY_DEPTH_MAX):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Pullback depth {depth_atr:.2f} ATR is outside the {side} band.",
                "Wait for a controlled pullback, then a turn back with the trend.",
            )

        # The pullback must not have broken the trend: price stays above EMA20
        # and the last bar turns back up.
        reclaimed = price > ema_fast
        turn = closes[-1] > closes[-2]

        if not (reclaimed and turn):
            return _build_signal(
                "trend-following",
                "HOLD",
                0.3,
                price,
                atr_pct,
                "Pullback has no turn-back trigger yet (EMA20 reclaim and turn).",
                "Enter on the first bar that reclaims EMA20 and turns with the trend.",
            )

        strength = min(1.0, (adx - min_adx) / 20.0)
        depth_quality = 1.0 - min(1.0, abs(depth_atr - 1.25) / 1.75)
        confidence = 0.45 + (0.25 * strength) + (0.2 * depth_quality)

        stop_loss = min(lows[-SWING_BARS:]) - (0.5 * atr_abs)
        risk = max(price - stop_loss, atr_abs * 0.25)
        take_profit = price + (2.0 * risk)

        stop_loss, take_profit = _round_rr_levels("BUY", stop_loss, take_profit)
        return StrategySignal(
            name="trend-following",
            action="BUY",
            confidence=round(max(0.0, min(0.99, confidence)), 4),
            entry_price=round(price, 5),
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_rule=(
                f"{depth_atr:.2f} ATR pullback in a {side} trend (ADX {adx:.1f}), "
                "EMA20 reclaimed, turn confirmed."
            ),
            exit_rule="Stop beyond the last swing; target 2R; exit on trend break.",
        )

    return CallableStrategyModule("trend-following", evaluate)
