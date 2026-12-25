"""Phase 0 signal contract: eligibility, abstention, confidence and candle anatomy."""

from __future__ import annotations

import math
import random

import pytest

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.pivot_breakout import resolve_pivot_action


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


def flat_series(n: int = 280) -> dict[str, list[float]]:
    closes = [100.0 + (0.0001 * math.sin(index)) for index in range(n)]
    return {
        "opens": [closes[0]] + closes[:-1],
        "closes": closes,
        "highs": [value + 0.001 for value in closes],
        "lows": [value - 0.001 for value in closes],
        "volumes": [100.0 for _ in closes],
    }


def window(series: dict[str, list[float]], index: int) -> dict[str, list[float]]:
    return {key: values[: index + 1] for key, values in series.items()}


@pytest.mark.parametrize(
    ("name", "timeframe", "regime", "expected"),
    [
        ("trend-following", "1h", "trend", True),
        ("trend-following", "1m", "trend", False),
        ("scalping", "1m", "trend", True),
        ("scalping", "1h", "trend", False),
        ("breakout", "1h", "trend", False),
        ("breakout", "1h", "breakout", True),
        ("mean-reversion", "1h", "range", True),
        ("mean-reversion", "1h", "trend", False),
        ("sentiment-bias", "1h", "any-regime", True),
        ("pivot-breakout", "1m", "breakout", False),
    ],
)
def test_eligibility_follows_declarations(name: str, timeframe: str, regime: str, expected: bool) -> None:
    engine = StrategyEngine(Settings())

    assert engine.is_eligible(name, timeframe, regime) is expected


def test_grid_does_not_declare_an_unreachable_low_volatility_regime() -> None:
    # Setup review Phase A item 3. The classifier never emits low-volatility;
    # grid gates low volatility itself with the ATR compression filter.
    engine = StrategyEngine(Settings())
    definition = next(item for item in engine.STRATEGY_DEFINITIONS if item["name"] == "grid")

    assert definition["suitable_regimes"] == ["range"]
    assert engine.is_eligible("grid", "1h", "range") is True
    assert engine.is_eligible("grid", "1h", "low-volatility") is False

    # No strategy may declare a regime the classifier cannot produce.
    classifier_labels = {
        "trend", "breakout", "volatile", "range", "balanced", "transitional", "insufficient-data"
    }
    for item in engine.STRATEGY_DEFINITIONS:
        declared = set(item["suitable_regimes"])
        assert declared <= classifier_labels | {"all", "experimental"}, item["name"]


@pytest.mark.parametrize("timeframe", ["1m", "5m", "15m", "1h", "4h", "1d"])
def test_no_strategy_votes_outside_its_declared_timeframe(timeframe: str) -> None:
    engine = StrategyEngine(Settings())
    data = make_series(7)

    for index in range(60, len(data["closes"]), 10):
        decision = engine.evaluate(window(data, index), timeframe)
        for signal in decision.all_strategies:
            definition = next(
                (item for item in engine.STRATEGY_DEFINITIONS if item["name"] == signal.name), None
            )
            if definition is None:  # engine-level fallback signals (regime-filter)
                continue
            assert timeframe in definition["supported_timeframes"], (timeframe, signal.name)
            if definition["suitable_regimes"] != ["all"]:
                if decision.regime == "balanced" and signal.name == "trend-following":
                    # Narrow reviewed exception: with a confirmed trend side,
                    # only trend-following may vote in balanced,
                    # their modules still enforce their own entry rules.
                    continue
                assert decision.regime in definition["suitable_regimes"], (timeframe, signal.name)


def test_trend_and_scalping_stay_flat_without_separation() -> None:
    engine = StrategyEngine(Settings(enabled_strategies="trend-following,scalping"))
    data = flat_series()

    for timeframe in ("1m", "1h"):
        decision = engine.evaluate(window(data, 200), timeframe)
        assert decision.action == "HOLD", timeframe
        for signal in decision.all_strategies:
            assert signal.action == "HOLD", (timeframe, signal.name)


def test_random_walk_is_mostly_hold() -> None:
    engine = StrategyEngine(Settings())
    data = make_series(1)
    total = 0
    holds = 0

    for index in range(60, len(data["closes"])):
        decision = engine.evaluate(window(data, index), "1h")
        total += 1
        holds += decision.action == "HOLD"

    assert holds / total >= 0.85


def test_confidence_is_agreement_not_a_floor() -> None:
    engine = StrategyEngine(Settings())
    data = make_series(4)

    confidences = [engine.evaluate(window(data, index), "1h").confidence for index in range(60, 200)]

    assert min(confidences) < 0.5
    assert max(confidences) <= 0.99


def test_trend_series_produces_buys_and_no_sells() -> None:
    # The RSI variants sell high RSI in an up-trend by design, so the combined
    # decision would hide what this test checks. Read the trend-following
    # signal from all_strategies instead of the combined action.
    engine = StrategyEngine(Settings())
    up = make_series(2, drift=0.00035)
    down = make_series(3, drift=-0.00035)

    def trend_actions(series) -> list[str]:
        actions = []
        for index in range(60, 220):
            decision = engine.evaluate(window(series, index), "1h")
            # A strategy that abstains is left out of all_strategies; treat that as HOLD.
            actions.append(next((s.action for s in decision.all_strategies if s.name == "trend-following"), "HOLD"))
        return actions

    up_actions = trend_actions(up)
    down_actions = trend_actions(down)

    # Trend-following is now long-only: BUY on up-trends, flat on down-trends.
    assert up_actions.count("BUY") > 0
    assert up_actions.count("SELL") == 0
    assert down_actions.count("BUY") == 0
    assert down_actions.count("SELL") == 0


def test_pivot_candle_anatomy_four_outcomes() -> None:
    common = {"pivot_high": 101.0, "pivot_low": 99.0, "volume_confirmed": True}

    support_wick = resolve_pivot_action(last_open=100.0, last_high=100.5, last_low=98.5, last_close=100.2, **common)
    support_break = resolve_pivot_action(last_open=100.0, last_high=100.2, last_low=98.5, last_close=98.6, **common)
    resistance_wick = resolve_pivot_action(last_open=100.0, last_high=101.5, last_low=99.8, last_close=99.9, **common)
    resistance_break = resolve_pivot_action(last_open=100.0, last_high=101.5, last_low=99.8, last_close=101.2, **common)

    assert support_wick == ("BUY", 0.70)
    assert support_break == ("SELL", 0.67)
    assert resistance_wick == ("SELL", 0.70)
    assert resistance_break == ("BUY", 0.67)


def test_pivot_volume_is_a_filter_not_a_gate() -> None:
    """The anatomy decides; volume only raises confidence."""
    quiet = resolve_pivot_action(
        last_open=100.0,
        last_high=101.5,
        last_low=99.8,
        last_close=101.2,
        pivot_high=101.0,
        pivot_low=99.0,
        volume_confirmed=False,
    )
    loud = resolve_pivot_action(
        last_open=100.0,
        last_high=101.5,
        last_low=99.8,
        last_close=101.2,
        pivot_high=101.0,
        pivot_low=99.0,
        volume_confirmed=True,
    )

    assert quiet == ("BUY", 0.61)
    assert loud == ("BUY", 0.67)


def test_engine_without_eligible_strategies_returns_hold() -> None:
    engine = StrategyEngine(Settings(enabled_strategies="sentiment-bias,multi-timeframe-confluence"))
    data = make_series(5)

    decision = engine.evaluate(window(data, 100), "5m")

    assert decision.action == "HOLD"
    assert decision.confidence == 0.0
    assert decision.all_strategies[0].name == "regime-filter"
    assert decision.selected_strategies == []


def test_one_minute_stays_flat_when_the_spread_is_wide() -> None:
    engine = StrategyEngine(Settings())
    data = make_series(2, drift=0.0006)

    actions = {
        engine.evaluate(window(data, index), "1m", spread_pct=0.01).action
        for index in range(60, 220)
    }

    assert "BUY" not in actions and "SELL" not in actions
