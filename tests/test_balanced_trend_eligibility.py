"""Balanced-regime trend eligibility (measured on real demo candles).

The regime classifier labels ~58% of real EURUSDz 1h bars "balanced",
its fallback when trend evidence is moderate. With a confirmed
directional trend side (up/down), trend-following must be allowed to
vote in balanced: the module still requires EMA20/EMA50 alignment
plus its own ADX gate, so eligibility only opens the door.

These tests pin the narrow rule:

* balanced + side up/down -> trend-following eligible at 1h;
* balanced + side none -> not eligible (no side, no vote);
* momentum, grid, mean-reversion and breakout stay CLOSED in
  balanced (measured: momentum has negative 24h expectancy at 1h
  and trades the random-walk contracts);
* other regimes are unchanged.
"""

from __future__ import annotations

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def _engine() -> StrategyEngine:
    return StrategyEngine(Settings())


def test_balanced_with_up_side_allows_trend_following():
    engine = _engine()
    assert engine.is_eligible("trend-following", "1h", "balanced", "up") is True


def test_balanced_with_down_side_allows_trend_following():
    engine = _engine()
    assert engine.is_eligible("trend-following", "1h", "balanced", "down") is True


def test_balanced_without_side_keeps_trend_following_out():
    engine = _engine()
    assert engine.is_eligible("trend-following", "1h", "balanced", "none") is False
    assert engine.is_eligible("trend-following", "1h", "balanced") is False


def test_balanced_side_does_not_open_other_strategies():
    engine = _engine()
    # Only trend-following is opened. Momentum stays out (see module doc).
    assert engine.is_eligible("momentum", "1h", "balanced", "up") is False
    assert engine.is_eligible("momentum", "1h", "balanced", "none") is False
    # breakout declares breakout+volatile; still closed in balanced.
    assert engine.is_eligible("breakout", "1h", "balanced", "up") is False


def test_balanced_without_side_keeps_range_strategies_out():
    engine = _engine()
    # Range strategies stay closed in balanced on both side variants.
    assert engine.is_eligible("grid", "1h", "balanced", "none") is False
    assert engine.is_eligible("grid", "1h", "balanced") is False
    assert engine.is_eligible("grid", "1h", "balanced", "up") is False
    assert engine.is_eligible("mean-reversion", "1h", "balanced", "none") is False


def test_trend_regime_still_allows_trend_following():
    engine = _engine()
    assert engine.is_eligible("trend-following", "1h", "trend", "up") is True
    assert engine.is_eligible("trend-following", "1h", "trend") is True
