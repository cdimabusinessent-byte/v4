"""Plan point 4: the central 1:2 reward-to-risk gate."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine, StrategyEngine
from app.domain.strategy.modules.base import CallableStrategyModule
from app.domain.strategy.types import StrategySignal


def flat_series(n: int = 80) -> dict[str, list[float]]:
    closes = [100.0] * n
    return {
        "opens": list(closes),
        "closes": list(closes),
        "highs": [100.1] * n,
        "lows": [99.9] * n,
        "volumes": [100.0] * n,
    }


def engine_with_levels(stop_loss: float, take_profit: float, settings: Settings | None = None) -> PaperStrategyEngine:
    def evaluate(context) -> StrategySignal:
        return StrategySignal(
            name="sentiment-bias",
            action="BUY",
            confidence=0.9,
            entry_price=round(context.price, 5),
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_rule="test",
            exit_rule="test",
        )

    engine = PaperStrategyEngine(settings or Settings(enabled_strategies="sentiment-bias"))
    engine._strategy_modules["sentiment-bias"] = CallableStrategyModule("sentiment-bias", evaluate)
    return engine


def test_sub_two_r_entry_is_blocked_and_levels_are_cleared() -> None:
    engine = engine_with_levels(stop_loss=99.0, take_profit=101.5)

    decision = engine.evaluate(flat_series(), "1h", cost_bps=0.0)

    assert decision.action == "HOLD"
    assert decision.confidence == 0.0
    assert decision.stop_loss is None
    assert decision.take_profit is None
    assert decision.block_reason is not None
    assert "Reward-to-risk" in decision.block_reason
    assert "1.500" in decision.block_reason
    assert "2.00:1" in decision.block_reason


def test_two_r_entry_passes_the_gate() -> None:
    engine = engine_with_levels(stop_loss=99.0, take_profit=102.0)

    decision = engine.evaluate(flat_series(), "1h", cost_bps=0.0)

    assert decision.action == "BUY"
    assert decision.stop_loss == 99.0
    assert decision.take_profit == 102.0
    assert decision.block_reason is None
    assert decision.reward_risk_ratio is not None
    assert decision.reward_risk_ratio >= 2.0


def test_ratio_floor_comes_from_settings() -> None:
    settings = Settings(enabled_strategies="sentiment-bias", min_reward_risk_ratio=3.0)
    engine = engine_with_levels(stop_loss=99.0, take_profit=102.0, settings=settings)

    decision = engine.evaluate(flat_series(), "1h", cost_bps=0.0)

    assert decision.action == "HOLD"
    assert decision.block_reason is not None
    assert "3.00:1" in decision.block_reason


def test_default_ratio_is_two() -> None:
    assert Settings().min_reward_risk_ratio == 2.0


def test_just_below_two_r_is_blocked() -> None:
    engine = engine_with_levels(stop_loss=99.0, take_profit=101.998)

    decision = engine.evaluate(flat_series(), "1h", cost_bps=0.0)

    assert decision.action == "HOLD"
    assert decision.block_reason is not None
    assert "1.998" in decision.block_reason
    assert "2.00:1" in decision.block_reason


def test_real_strategy_entries_meet_the_gate() -> None:
    r = random.Random(2)
    closes = [100.0]
    for _ in range(279):
        closes.append(closes[-1] * (1.0 + 0.00035 + r.gauss(0, 0.0012)))
    highs = [c * (1 + abs(r.gauss(0, 0.0006))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, 0.0006))) for c in closes]
    series = {
        "opens": [closes[0]] + closes[:-1],
        "closes": closes,
        "highs": highs,
        "lows": lows,
        "volumes": [100.0 + r.random() * 40 for _ in closes],
    }
    engine = StrategyEngine(Settings())
    ratios = []
    for index in range(60, 220):
        window = {key: values[: index + 1] for key, values in series.items()}
        decision = engine.evaluate(window, "1h", cost_bps=0.5)
        if decision.action in {"BUY", "SELL"}:
            assert decision.reward_risk_ratio is not None
            assert decision.reward_risk_ratio >= 2.0
            ratios.append(decision.reward_risk_ratio)

    assert ratios
