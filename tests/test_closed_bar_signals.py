"""Closed-bar signal tests (strategy quality, demo MT5 work).

A candle that is still open must never create a signal. MT5 and
Binance both return the forming candle as the last row. The engine
now drops that last row before any strategy sees the series, so a
signal can only come from closed candles.

These tests prove:

* a wild last (forming) candle cannot change the decision;
* a short series still returns HOLD, never a crash;
* the live entry price stays the last closed close, not the forming
  candle close.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def _series(closes):
    highs = [c + 0.001 for c in closes]
    lows = [c - 0.001 for c in closes]
    volumes = [100.0] * len(closes)
    return {"closes": list(closes), "highs": highs, "lows": lows, "volumes": volumes}


def _engine():
    return StrategyEngine(Settings())


def test_wild_forming_candle_cannot_change_the_decision():
    # A calm rising series, then one wild forming candle at the end.
    base = [1.1000 + i * 0.0002 for i in range(120)]
    clean = _series(base[:-1] + [base[-1]])
    wild = _series(base[:-1] + [base[-1] * 1.05])
    engine = _engine()
    clean_decision = engine.evaluate(clean, "1h")
    wild_decision = engine.evaluate(wild, "1h")
    assert wild_decision.action == clean_decision.action
    assert wild_decision.confidence == clean_decision.confidence
    assert [s.action for s in wild_decision.all_strategies] == [
        s.action for s in clean_decision.all_strategies
    ]


def test_short_series_still_holds_without_a_crash():
    engine = _engine()
    decision = engine.evaluate(_series([1.1] * 10), "1h")
    assert decision.action == "HOLD"


def test_entry_price_is_the_last_closed_close():
    base = [1.1000 + i * 0.0002 for i in range(120)]
    series = _series(base[:-1] + [base[-1] * 1.05])
    engine = _engine()
    decision = engine.evaluate(series, "1h")
    for signal in decision.all_strategies:
        assert signal.entry_price == pytest.approx(series["closes"][-2], rel=1e-4)
