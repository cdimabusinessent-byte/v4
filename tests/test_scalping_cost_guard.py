"""1m coverage: momentum and grid corroborate scalping, and spread is gated."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.scalping import create_module


def make_series(seed: int, n: int = 280, drift: float = 0.0, vol: float = 0.0012):
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def window(series: dict[str, list[float]], index: int) -> dict[str, list[float]]:
    return {key: values[: index + 1] for key, values in series.items()}


def scalping_context(spread_pct: float | None) -> StrategyContext:
    closes = [100.0 + (index * 0.01) for index in range(120)]
    volumes = [100.0] * 119 + [500.0]
    return StrategyContext(
        closes=closes,
        highs=[value + 0.005 for value in closes],
        lows=[value - 0.005 for value in closes],
        volumes=volumes,
        timeframe="1m",
        atr_pct=0.002,
        price=closes[-1],
        spread_pct=spread_pct,
    )


def test_1m_has_two_corroborating_strategies() -> None:
    engine = StrategyEngine(Settings())

    assert engine.is_eligible("momentum", "1m", "trend") is True
    assert engine.is_eligible("grid", "1m", "range") is True
    assert engine.is_eligible("scalping", "1m", "range") is False


def test_scalping_blocks_when_spread_is_wide() -> None:
    signal = create_module().evaluate(scalping_context(spread_pct=0.01))

    assert signal.action == "HOLD"
    assert "Spread is more than 25% of ATR" in signal.entry_rule


def test_scalping_allows_a_narrow_spread() -> None:
    signal = create_module().evaluate(scalping_context(spread_pct=0.0001))

    assert "Spread is more than 25% of ATR" not in signal.entry_rule


def test_engine_forwards_the_spread() -> None:
    engine = StrategyEngine(Settings(enabled_strategies="scalping,momentum"))
    series = make_series(2, drift=0.0006)

    narrow_actions = []
    for index in range(60, 220, 10):
        decision = engine.evaluate(window(series, index), "1m", spread_pct=0.0001)
        narrow_actions.extend(signal.action for signal in decision.all_strategies if signal.name == "scalping")

        wide = engine.evaluate(window(series, index), "1m", spread_pct=0.01)
        for signal in wide.all_strategies:
            if signal.name == "scalping":
                assert signal.action == "HOLD"
                assert "Spread is more than 25% of ATR" in signal.entry_rule

    assert "BUY" in narrow_actions or "SELL" in narrow_actions


def test_1m_trend_can_produce_a_buy() -> None:
    engine = StrategyEngine(Settings())
    series = make_series(2, drift=0.0006)

    actions = [
        engine.evaluate(window(series, index), "1m", spread_pct=0.0001).action
        for index in range(60, 220)
    ]

    assert actions.count("BUY") > 0
