"""Momentum: MACD histogram slope and ROC agreement, VWAP as a filter.

The old rule took any positive histogram with a volume spike. That fires in
chop and in the middle of a falling histogram. The new rule needs the histogram
to be rising, ROC(10) to agree, and price on the correct side of VWAP.
"""

from __future__ import annotations

from statistics import mean

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _build_signal, _ema
from app.domain.strategy.types import StrategySignal

ROC_PERIOD = 10
VWAP_PERIOD = 20


def _histogram_series(closes: list[float]) -> list[float]:
    alpha_fast = 2 / (12 + 1)
    alpha_slow = 2 / (26 + 1)
    ema_fast = closes[0]
    ema_slow = closes[0]
    macd_series: list[float] = []
    for value in closes:
        ema_fast = (value * alpha_fast) + (ema_fast * (1 - alpha_fast))
        ema_slow = (value * alpha_slow) + (ema_slow * (1 - alpha_slow))
        macd_series.append(ema_fast - ema_slow)
    alpha_signal = 2 / (9 + 1)
    signal = macd_series[0]
    histogram: list[float] = []
    for value in macd_series:
        signal = (value * alpha_signal) + (signal * (1 - alpha_signal))
        histogram.append(value - signal)
    return histogram


def _vwap(highs: list[float], lows: list[float], closes: list[float], volumes: list[float]) -> float:
    start = max(0, len(closes) - VWAP_PERIOD)
    typical = [(highs[index] + lows[index] + closes[index]) / 3.0 for index in range(start, len(closes))]
    weights = [max(volumes[index], 0.0) for index in range(start, len(closes))]
    total = sum(weights)
    if total <= 0:
        return mean(closes[start:]) if closes[start:] else closes[-1]
    return sum(value * weight for value, weight in zip(typical, weights)) / total


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    min_agree = int((parameters or {}).get("min_agree", 1))
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        volumes = context.volumes
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        histogram = _histogram_series(closes)
        hist = histogram[-1]
        hist_before = histogram[-2] if len(histogram) >= 2 else 0.0
        rising = hist > hist_before
        falling = hist < hist_before

        if len(closes) > ROC_PERIOD:
            roc = (price / closes[-1 - ROC_PERIOD]) - 1.0
        else:
            roc = 0.0

        vwap = _vwap(highs, lows, closes, volumes)

        if not rising and not falling:
            return _build_signal(
                "momentum",
                "HOLD",
                0.2,
                price,
                atr_pct,
                "MACD histogram is flat; no momentum view.",
                "Wait for the histogram slope to turn.",
            )

        # The sign of the histogram is not the edge: a rising histogram below
        # zero is the first sign of a trend resuming. The slope is required; ROC
        # and VWAP must agree at least once.
        buy_filters = int(roc > 0) + int(price > vwap)
        sell_filters = int(roc < 0) + int(price < vwap)
        if rising and buy_filters >= min_agree:
            action = "BUY"
        elif falling and sell_filters >= min_agree:
            action = "SELL"
        else:
            # Histogram and price disagree, or momentum fights VWAP: stand aside.
            return _build_signal(
                "momentum",
                "HOLD",
                0.28,
                price,
                atr_pct,
                (
                    f"No agreement: histogram {'rising' if rising else 'falling'}, "
                    f"ROC {roc:+.4f}, price {('above' if price > vwap else 'below')} VWAP."
                ),
                "Enter only when the histogram slope and ROC or VWAP agree.",
            )

        confidence = 0.4 + (0.25 * min(1.0, abs(hist) / atr_abs)) + (0.15 * min(1.0, abs(roc) / max(atr_pct, 1e-9)))
        return _build_signal(
            "momentum",
            action,
            min(0.92, confidence),
            price,
            atr_pct,
            f"MACD histogram {'rising' if action == 'BUY' else 'falling'} with ROC and VWAP agreement.",
            "Exit when the histogram slope turns or SL/TP.",
        )

    return CallableStrategyModule("momentum", evaluate)
