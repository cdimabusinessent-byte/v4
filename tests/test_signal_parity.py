"""Parity guard for the strategy signal path.

The golden values in ``tests/golden/signal_golden.json`` were captured from
``app.domain.strategy.engine`` (the engine used by the live trading service)
after the Phase 0 signal-contract change (eligibility filter, quorum rule,
abstention). A change to these numbers changes live signals, so update the
goldens only with a reviewed signal change.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine

GOLDEN = json.loads((Path(__file__).parent / "golden" / "signal_golden.json").read_text())

EXPECTED_STRATEGY_NAMES = [
    "trend-following",
    "breakout",
    "scalping",
    "mean-reversion",
    "momentum",
    "smart-money-concepts",
    "grid",
    "sentiment-bias",
    "pattern-heuristic",
    "multi-timeframe-confluence",
    "pivot-breakout",
    "rsi-signal",
    "rsi-signal-gbpusdz",
    "rsi-signal-usdjpyz",
    "rsi-signal-audusdz",
    "rsi-signal-usdcadz",
    "rsi-signal-nzdusdz",
    "rsi-signal-usdchfz",
]


def make_series(seed: int, n: int = 240, drift: float = 0.0, wave: float = 0.0, vol: float = 0.0005):
    closes = []
    price = 100.0
    for i in range(n):
        move = drift + (wave * math.sin(i / 7.0)) + (vol * math.sin(i / 2.3))
        price = price * (1.0 + move)
        closes.append(round(price, 6))
    highs = [round(c * (1.0 + 0.0008 + vol * 0.5), 6) for c in closes]
    lows = [round(c * (1.0 - 0.0008 - vol * 0.5), 6) for c in closes]
    volumes = [round(100.0 + 40.0 * (1.0 + math.sin((i + seed) / 3.0)), 6) for i in range(n)]
    return {"closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


CASES = {
    "flat": make_series(0, drift=0.0, wave=0.0),
    "up-trend": make_series(1, drift=0.0008, wave=0.0),
    "down-trend": make_series(2, drift=-0.0008, wave=0.0),
    "high-vol": make_series(3, drift=0.0, wave=0.004, vol=0.003),
    "low-vol": make_series(4, drift=0.0, wave=0.0, vol=0.00005),
}


def build_engine(enabled_strategies: str | None) -> StrategyEngine:
    settings = Settings() if enabled_strategies is None else Settings(enabled_strategies=enabled_strategies)
    return StrategyEngine(settings)


@pytest.mark.parametrize("engine_name", sorted(GOLDEN["engines"]))
def test_signals_match_golden(engine_name: str) -> None:
    golden = GOLDEN["engines"][engine_name]
    engine = build_engine(golden["enabled_strategies"])

    assert engine.active_strategy_names == golden["active"]

    for case_name, by_timeframe in golden["cases"].items():
        series = CASES[case_name]
        for timeframe, expected in by_timeframe.items():
            decision = engine.evaluate(series, timeframe)
            label = f"{engine_name}/{case_name}/{timeframe}"

            assert decision.action == expected["action"], label
            assert decision.confidence == pytest.approx(expected["confidence"], abs=1e-9), label
            assert decision.stop_loss == pytest.approx(expected["stop_loss"], abs=1e-9), label
            assert decision.take_profit == pytest.approx(expected["take_profit"], abs=1e-9), label
            assert decision.regime == expected["regime"], label
            assert [
                [signal.name, signal.action, signal.confidence] for signal in decision.all_strategies
            ] == expected["strategies"], label


def test_strategy_catalog_is_stable_and_complete() -> None:
    first = StrategyEngine(Settings()).strategy_catalog()
    second = StrategyEngine(Settings()).strategy_catalog()

    assert first == second
    assert [item["name"] for item in first] == EXPECTED_STRATEGY_NAMES
    for item in first:
        assert set(item) == {
            "name",
            "description",
            "supported_timeframes",
            "suitable_regimes",
            "parameters",
            "enabled",
        }
        assert isinstance(item["parameters"], list)


def test_governance_hold_is_preserved() -> None:
    engine = build_engine("trend-following")
    engine.apply_governance([])
    series = CASES["up-trend"]

    decision = engine.evaluate(series, "1h")

    assert decision.action == "HOLD"
    assert decision.confidence == 0.0
    assert decision.regime == "governance-hold"


def test_signal_value_objects_have_one_identity() -> None:
    from app.domain.strategy.types import StrategyDecision, StrategySignal
    from app.services.strategy_engine import StrategyDecision as LegacyDecision
    from app.services.strategy_engine import StrategySignal as LegacySignal

    assert LegacyDecision is StrategyDecision
    assert LegacySignal is StrategySignal
