"""Regime classification with trend strength, volatility and hysteresis.

The classifier works on a closed-candle window and is stateless: the label for
bar t uses data up to t only, and a regime change is confirmed only when two
consecutive bars agree. That keeps it replayable for backtests.

Labels stay in the vocabulary the strategies already declare:
``trend``, ``breakout``, ``volatile``, ``range``, ``balanced`` and
``transitional``. Inside, the classifier tracks a 3x3 idea: trend side
(up/down/none) crossed with a volatility band (low/normal/high).
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, pstdev

from app.domain.strategy.modules.utils import _ema


@dataclass(frozen=True, slots=True)
class RegimeState:
    label: str
    trend_side: str
    volatility: str
    adx: float
    atr_pct: float
    atr_percentile: float
    variance_ratio: float


def _atr_pct_at(highs: list[float], lows: list[float], closes: list[float], end: int, period: int = 14) -> float:
    if end < 2:
        return 0.002
    start = max(1, end - period)
    ranges = [
        max(highs[index] - lows[index], abs(highs[index] - closes[index - 1]), abs(lows[index] - closes[index - 1]))
        for index in range(start, end)
    ]
    atr = mean(ranges) if ranges else 0.0
    return atr / max(closes[end - 1], 1e-9)


def _percentile(values: list[float], value: float) -> float:
    if not values:
        return 50.0
    return 100.0 * sum(1 for item in values if item <= value) / len(values)


def _trend_tstat(closes: list[float], window: int = 100) -> float:
    """Signal-to-noise of the drift: |mean| / (stdev / sqrt(n)).

    Unlike an ATR-normalised slope this does not inflate when ATR is small.
    """
    usable = min(window, len(closes) - 1)
    if usable < 20:
        return 0.0
    returns = [
        (closes[index] / closes[index - 1]) - 1.0
        for index in range(len(closes) - usable, len(closes))
        if closes[index - 1]
    ]
    if len(returns) < 10:
        return 0.0
    deviation = pstdev(returns)
    if deviation <= 0:
        return 0.0
    return mean(returns) / (deviation / (len(returns) ** 0.5))


def _variance_ratio(closes: list[float], window: int = 100, k: int = 5) -> float:
    """Overlapping variance ratio, demeaned. 1.0 = random walk, >1 = trending."""
    if len(closes) < window + k + 1:
        return 1.0
    returns = [
        (closes[index] / closes[index - 1]) - 1.0
        for index in range(len(closes) - window, len(closes))
        if closes[index - 1]
    ]
    if len(returns) < k * 4:
        return 1.0
    mean_one = mean(returns)
    variance_one = sum((value - mean_one) ** 2 for value in returns) / (len(returns) - 1)
    if variance_one <= 0:
        return 1.0
    aggregated = [sum(returns[index:index + k]) for index in range(len(returns) - k + 1)]
    mean_k = mean(aggregated)
    variance_k = sum((value - mean_k) ** 2 for value in aggregated) / (len(aggregated) - 1)
    return variance_k / (k * variance_one)


def _adx(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    period: int = 14,
) -> tuple[float, float, float]:
    """Wilder ADX with +DI and -DI. Returns (adx, plus_di, minus_di)."""
    if len(closes) < period * 2 + 1:
        return 0.0, 0.0, 0.0

    true_ranges: list[float] = []
    plus_moves: list[float] = []
    minus_moves: list[float] = []
    for index in range(1, len(closes)):
        up = highs[index] - highs[index - 1]
        down = lows[index - 1] - lows[index]
        plus_moves.append(up if up > down and up > 0 else 0.0)
        minus_moves.append(down if down > up and down > 0 else 0.0)
        true_ranges.append(
            max(
                highs[index] - lows[index],
                abs(highs[index] - closes[index - 1]),
                abs(lows[index] - closes[index - 1]),
            )
        )

    def wilder(values: list[float]) -> list[float]:
        total = sum(values[:period])
        smoothed = [total]
        for value in values[period:]:
            total = total - (total / period) + value
            smoothed.append(total)
        return smoothed

    tr_smoothed = wilder(true_ranges)
    plus_smoothed = wilder(plus_moves)
    minus_smoothed = wilder(minus_moves)

    dx: list[float] = []
    for tr_value, plus_value, minus_value in zip(tr_smoothed, plus_smoothed, minus_smoothed):
        if tr_value <= 0:
            dx.append(0.0)
            continue
        plus_di = 100.0 * plus_value / tr_value
        minus_di = 100.0 * minus_value / tr_value
        total_di = plus_di + minus_di
        dx.append(100.0 * abs(plus_di - minus_di) / total_di if total_di > 0 else 0.0)

    last_tr = tr_smoothed[-1]
    plus_di = 100.0 * plus_smoothed[-1] / last_tr if last_tr > 0 else 0.0
    minus_di = 100.0 * minus_smoothed[-1] / last_tr if last_tr > 0 else 0.0
    return mean(dx[-period:]), plus_di, minus_di


class RegimeClassifier:
    """Classifies the last closed bar, with two-bar confirmation."""

    TREND_ADX: float = 25.0
    RANGE_ADX: float = 25.0
    TREND_TSTAT: float = 3.0
    RANGE_TSTAT: float = 2.5
    VOLATILE_PERCENTILE: float = 90.0
    VOLATILE_ATR_RATIO: float = 1.3
    BREAKOUT_VOLUME_RATIO: float = 1.6

    def classify(self, series: dict[str, list[float]]) -> RegimeState:
        closes = series.get("closes") or []
        if len(closes) < 62:
            return self.label_at(series, len(closes))

        now = self.label_at(series, len(closes))
        previous = self.label_at(series, len(closes) - 1)
        before_previous = self.label_at(series, len(closes) - 2)
        if self._same(now, previous):
            return now
        if self._same(previous, before_previous):
            # One bar is not enough to change regime: keep the established label.
            return previous
        return RegimeState(
            "transitional",
            now.trend_side,
            now.volatility,
            now.adx,
            now.atr_pct,
            now.atr_percentile,
            now.variance_ratio,
        )

    def label_at(self, series: dict[str, list[float]], end: int) -> RegimeState:
        closes = (series.get("closes") or [])[:end]
        highs = (series.get("highs") or [])[:end]
        lows = (series.get("lows") or [])[:end]
        volumes = (series.get("volumes") or [])[:end]
        if len(closes) < 60 or len(highs) < 60 or len(lows) < 60:
            return RegimeState("insufficient-data", "none", "normal", 0.0, 0.0, 50.0, 1.0)

        adx, plus_di, minus_di = _adx(highs, lows, closes)
        atr_pct = _atr_pct_at(highs, lows, closes, len(closes))
        history_start = max(20, len(closes) - 100)
        atr_history = [_atr_pct_at(highs, lows, closes, index) for index in range(history_start, len(closes) + 1)]
        atr_percentile = _percentile(atr_history, atr_pct)
        volatility = "low" if atr_percentile < 25 else "high" if atr_percentile > 75 else "normal"

        ema_fast = _ema(closes, 20)
        ema_slow = _ema(closes, 50)
        ema_slow_before = _ema(closes[:-20], 50) if len(closes) > 80 else ema_slow
        price = max(closes[-1], 1e-9)
        slope_atr = abs(ema_slow - ema_slow_before) / price / max(atr_pct, 1e-9)
        side = "none"
        if ema_fast > ema_slow and plus_di > minus_di and ema_slow >= ema_slow_before:
            side = "up"
        elif ema_fast < ema_slow and minus_di > plus_di and ema_slow <= ema_slow_before:
            side = "down"
        variance_ratio = _variance_ratio(closes)

        volume_spike = False
        if volumes:
            baseline = mean(volumes[-20:]) if volumes[-20:] else 0.0
            volume_spike = baseline > 0 and volumes[-1] > baseline * self.BREAKOUT_VOLUME_RATIO

        atr_baseline = mean(atr_history) if atr_history else atr_pct
        atr_ratio = atr_pct / max(atr_baseline, 1e-12)
        trend_tstat = _trend_tstat(closes)

        if adx >= self.TREND_ADX and side != "none" and abs(trend_tstat) >= self.TREND_TSTAT:
            label = "trend"
        elif volume_spike and atr_percentile > 60 and atr_ratio > 1.2:
            label = "breakout"
        elif (
            atr_percentile >= self.VOLATILE_PERCENTILE
            and atr_ratio >= self.VOLATILE_ATR_RATIO
            and adx < self.TREND_ADX
        ):
            label = "volatile"
        elif adx < self.TREND_ADX and abs(trend_tstat) < self.RANGE_TSTAT:
            label = "range"
        else:
            label = "balanced"

        return RegimeState(
            label=label,
            trend_side=side,
            volatility=volatility,
            adx=round(adx, 4),
            atr_pct=round(atr_pct, 8),
            atr_percentile=round(atr_percentile, 2),
            variance_ratio=round(variance_ratio, 4),
        )

    @staticmethod
    def _same(left: RegimeState, right: RegimeState) -> bool:
        return left.label == right.label and left.trend_side == right.trend_side
