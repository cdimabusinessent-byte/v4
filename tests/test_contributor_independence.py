"""Phase 2: correlated contributors are one view, not two."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.independence import correlation
from app.domain.strategy.modules.base import CallableStrategyModule
from app.domain.strategy.modules.utils import _build_signal
from app.domain.strategy.types import StrategySignal


def make_series(n: int = 120) -> dict[str, list[float]]:
    r = random.Random(7)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + r.gauss(0, 0.001)))
    highs = [c * 1.0005 for c in closes]
    lows = [c * 0.9995 for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def periodic_module(name: str, period: int) -> CallableStrategyModule:
    """A fake strategy that votes BUY every ``period`` bars and SELL otherwise."""

    def evaluate(context) -> StrategySignal:  # noqa: ANN001
        index = len(context.closes) - 1
        action = "BUY" if index % period == 0 else "SELL"
        return _build_signal(name, action, 0.6, context.price, context.atr_pct, "fake", "fake")

    return CallableStrategyModule(name, evaluate)


def engine_with_fakes(*fakes: CallableStrategyModule) -> StrategyEngine:
    engine = StrategyEngine(Settings())
    for fake in fakes:
        engine._strategy_modules[fake.strategy_id] = fake
    return engine


def supporter(name: str) -> StrategySignal:
    return StrategySignal(name, "BUY", 0.6, 100.0, 99.0, 102.0, "fake", "fake")


def test_correlation_of_identical_votes_is_one() -> None:
    assert correlation([1.0, -1.0, 1.0, -1.0], [1.0, -1.0, 1.0, -1.0]) > 0.99
    assert correlation([1.0, -1.0, 1.0, -1.0], [-1.0, 1.0, -1.0, 1.0]) < -0.99


def test_correlation_of_mixed_periods_is_low() -> None:
    even = [1.0 if index % 2 == 0 else -1.0 for index in range(20)]
    every_third = [1.0 if index % 3 == 0 else -1.0 for index in range(20)]

    assert abs(correlation(even, every_third)) < 0.5


def test_flat_vote_vectors_are_dependent_when_they_share_a_side() -> None:
    assert correlation([1.0] * 20, [1.0] * 20) == 1.0
    assert correlation([1.0] * 20, [-1.0] * 20) == -1.0
    assert correlation([0.0] * 20, [1.0] * 20) == 0.0


def test_correlated_contributors_block_the_entry() -> None:
    engine = engine_with_fakes(periodic_module("corr-a", 2), periodic_module("corr-b", 2))
    data = make_series()
    data = {key: values[:120] for key, values in data.items()}

    verdict = engine.assess_independence(
        [supporter("corr-a"), supporter("corr-b")], data, "1h"
    )

    assert verdict["independent"] is False
    assert verdict["max_abs_correlation"] >= 0.5
    assert "counted twice" in verdict["reason"]
    assert len(verdict["pairs"]) == 1


def test_independent_contributors_pass() -> None:
    engine = engine_with_fakes(periodic_module("corr-a", 2), periodic_module("corr-c", 3))
    data = make_series()
    data = {key: values[:120] for key, values in data.items()}

    verdict = engine.assess_independence(
        [supporter("corr-a"), supporter("corr-c")], data, "1h"
    )

    assert verdict["independent"] is True
    assert verdict["max_abs_correlation"] < 0.5
    assert verdict["reason"] is None


def test_one_contributor_is_never_independent() -> None:
    engine = engine_with_fakes(periodic_module("corr-a", 2))
    data = make_series()

    verdict = engine.assess_independence([supporter("corr-a")], data, "1h")

    assert verdict["independent"] is False
    assert verdict["pairs"] == []
    assert verdict["max_abs_correlation"] is None
