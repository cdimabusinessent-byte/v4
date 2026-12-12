"""Contributor independence: two votes are not two pieces of evidence.

Two strategies that always vote together are one view counted twice. This module
replays a strategy over the last few bars and turns its votes into a vector
(BUY = +1, SELL = -1, HOLD = 0). The correlation of two vectors tells the engine
whether the contributors are independent (absolute correlation under 0.5) or the
same view repeated.

The replay is stateless: it uses only the series the caller already passed, so a
decision stays a pure function of its inputs.
"""

from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

SIGN = {"BUY": 1.0, "SELL": -1.0, "HOLD": 0.0}

# Absolute correlation at or above this value means the votes are one view.
MAX_INDEPENDENT_CORRELATION = 0.5

# Bars replayed per contributor. Twenty votes is short enough to describe the
# current behaviour and long enough to have dispersion.
VOTE_WINDOW = 20


def vote_vector(
    module,
    series: dict[str, list[float]],
    timeframe: str,
    spread_pct: float | None,
    window: int = VOTE_WINDOW,
) -> list[float]:
    """Directional votes of one strategy over the last ``window`` bars."""
    closes = series["closes"]
    highs = series["highs"]
    lows = series["lows"]
    volumes = series["volumes"]
    opens = series.get("opens")
    start = max(60, len(closes) - window)
    votes: list[float] = []
    for index in range(start, len(closes)):
        history = slice(0, index + 1)
        bar_closes = closes[history]
        bar_highs = highs[history]
        bar_lows = lows[history]
        context = StrategyContext(
            closes=bar_closes,
            highs=bar_highs,
            lows=bar_lows,
            volumes=volumes[history],
            timeframe=timeframe,
            atr_pct=_atr_pct(bar_highs, bar_lows, bar_closes),
            price=bar_closes[-1],
            opens=opens[history] if opens is not None else None,
            spread_pct=spread_pct,
        )
        signal = module.evaluate(context)
        votes.append(SIGN.get(signal.action, 0.0))
    return votes


def correlation(left: list[float], right: list[float]) -> float:
    """Pearson correlation, with a defined answer for flat vote vectors.

    A vector with no dispersion has no Pearson correlation. A strategy that only
    ever votes one way is fully dependent on any other voter on that side, so the
    fallback returns +1 when the mean votes agree in sign, -1 when they differ,
    and 0 when a mean vote is absent.
    """
    size = min(len(left), len(right))
    if size < 2:
        return 1.0
    a = left[-size:]
    b = right[-size:]
    deviation_a = pstdev(a)
    deviation_b = pstdev(b)
    if deviation_a < 1e-9 or deviation_b < 1e-9:
        mean_a = mean(a)
        mean_b = mean(b)
        if abs(mean_a) < 1e-9 or abs(mean_b) < 1e-9:
            return 0.0
        return 1.0 if (mean_a > 0) == (mean_b > 0) else -1.0
    mean_a = mean(a)
    mean_b = mean(b)
    covariance = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b)) / size
    return covariance / (deviation_a * deviation_b)
