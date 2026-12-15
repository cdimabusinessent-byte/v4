"""Mean reversion: a z-score extreme in a quiet market, not any RSI reading.

The old rule needed RSI 32 with price below the lower Bollinger band, but it ran
in trends too. The new rule needs |z| > 2 against the 20-bar basis, ADX < 18 so
the market is not trending, and a time stop because a reversion that does not
happen is a failed setup.
"""

from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _safe_rsi
from app.domain.strategy.regime import _adx
from app.domain.strategy.types import StrategySignal

Z_THRESHOLD = 2.0
MAX_ADX = 18.0
MAX_HOLD_BARS = 20


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    z_threshold = float((parameters or {}).get("z_threshold", Z_THRESHOLD))
    max_adx = float((parameters or {}).get("max_adx", MAX_ADX))

    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        price = closes[-1]

        if len(closes) < 21:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Not enough bars for a 20-bar z-score.",
                "Wait for history.",
            )

        basis = mean(closes[-20:])
        deviation = pstdev(closes[-20:])
        if deviation <= 0:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "Zero dispersion; no reversion edge.",
                "Wait for a spread.",
            )
        z_score = (price - basis) / deviation
        adx, _plus_di, _minus_di = _adx(context.highs, context.lows, closes)

        if adx >= max_adx:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"ADX {adx:.1f} is {max_adx:g} or more; the market is trending, not ranging.",
                f"Wait for a range with ADX under {max_adx:g}.",
            )

        if abs(z_score) < z_threshold:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Z-score {z_score:+.2f} is inside the {z_threshold:g} band.",
                f"Wait for a {z_threshold:g}-sigma stretch.",
            )

        rsi = _safe_rsi(closes, 14)
        if z_score <= -z_threshold and rsi > 45:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Price is {z_score:+.2f} sigma low but RSI {rsi:.0f} does not confirm.",
                "Wait for RSI confirmation below 45.",
            )
        if z_score >= z_threshold and rsi < 55:
            return _build_signal(
                "mean-reversion",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Price is {z_score:+.2f} sigma high but RSI {rsi:.0f} does not confirm.",
                "Wait for RSI confirmation above 55.",
            )

        action = "BUY" if z_score < 0 else "SELL"
        confidence = 0.5 + (0.2 * min(1.0, (abs(z_score) - z_threshold) / 1.0))

        return _build_signal(
            "mean-reversion",
            action,
            min(0.85, confidence),
            price,
            atr_pct,
            f"{z_score:+.2f} sigma from the 20-bar basis with ADX {adx:.1f} and RSI {rsi:.0f}.",
            f"Target the basis; time stop after {MAX_HOLD_BARS} bars.",
        )

    return CallableStrategyModule("mean-reversion", evaluate)
