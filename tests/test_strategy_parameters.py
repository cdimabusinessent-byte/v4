"""Strategy catalog and per-strategy parameters (TODO item 14, Step 1)."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.domain.strategy.engine import (
    STRATEGY_PARAMETER_SPECS,
    StrategyEngine,
    normalize_strategy_parameters,
    strategy_catalog_names,
)


def _series(closes: list[float]) -> dict[str, list[float]]:
    return {
        "opens": [value - 0.1 for value in closes],
        "highs": [value + 0.2 for value in closes],
        "lows": [value - 0.2 for value in closes],
        "closes": list(closes),
        "volumes": [100.0 + index for index in range(len(closes))],
    }


def _trending_series(length: int = 80) -> dict[str, list[float]]:
    closes = [100.0 + index * 0.05 for index in range(length)]
    return {
        "opens": [value - 0.05 for value in closes],
        "highs": [value + 0.6 for value in closes],
        "lows": [value - 0.6 for value in closes],
        "closes": closes,
        "volumes": [100.0 + index for index in range(length)],
    }


def test_catalog_lists_strategy_names_and_parameter_specs():
    engine = StrategyEngine(Settings())
    catalog = engine.strategy_catalog()
    names = [item["name"] for item in catalog]
    assert names == strategy_catalog_names()
    assert len(names) == 11
    assert "pivot-breakout" in names

    by_name = {item["name"]: item for item in catalog}
    for strategy_name in ("trend-following", "breakout", "mean-reversion", "sentiment-bias"):
        params = {param["name"]: param for param in by_name[strategy_name]["parameters"]}
        assert set(params) == set(STRATEGY_PARAMETER_SPECS[strategy_name])
        for spec in params.values():
            assert {"type", "default", "min", "max", "description"} <= set(spec)
    assert by_name["trend-following"]["parameters"][0]["name"] == "min_adx"
    assert by_name["trend-following"]["parameters"][0]["default"] == 22.0
    # Strategies without listed parameters still return an empty list.
    assert by_name["scalping"]["parameters"] == []


def test_normalize_strategy_parameters_accepts_and_rejects_values():
    normalized = normalize_strategy_parameters(
        {
            "breakout": {"lookback": "55", "min_volume_z": 1.5},
            "mean-reversion": {"z_threshold": 2.2},
            "scalping": {},
        }
    )
    assert normalized == {
        "breakout": {"lookback": 55.0, "min_volume_z": 1.5},
        "mean-reversion": {"z_threshold": 2.2},
    }
    assert normalize_strategy_parameters(None) == {}

    with pytest.raises(ValueError, match="Unknown strategy"):
        normalize_strategy_parameters({"no-such-strategy": {"min_adx": 20}})
    with pytest.raises(ValueError, match="Unknown parameter"):
        normalize_strategy_parameters({"breakout": {"not_a_param": 1}})
    with pytest.raises(ValueError, match="between"):
        normalize_strategy_parameters({"trend-following": {"min_adx": 999}})
    with pytest.raises(ValueError, match="whole number"):
        normalize_strategy_parameters({"breakout": {"lookback": 40.5}})
    with pytest.raises(ValueError, match="number"):
        normalize_strategy_parameters({"breakout": {"lookback": "many"}})
    with pytest.raises(ValueError, match="number"):
        normalize_strategy_parameters({"breakout": {"lookback": True}})


def test_engine_uses_sentiment_bias_min_bias_parameter():
    settings = Settings(enabled_strategies="sentiment-bias", news_sentiment_bias="0.5")
    series = _trending_series()

    default_engine = StrategyEngine(settings)
    default_decision = default_engine.evaluate(series, "1h")
    default_signal = default_decision.all_strategies[0]
    assert default_signal.name == "sentiment-bias"
    assert default_signal.action == "BUY"

    strict_engine = StrategyEngine(settings, strategy_parameters={"sentiment-bias": {"min_bias": 0.9}})
    strict_decision = strict_engine.evaluate(series, "1h")
    strict_signal = strict_decision.all_strategies[0]
    assert strict_signal.action == "HOLD"
    assert "0.9" in strict_signal.entry_rule or "0.9" in strict_signal.exit_rule


def test_apply_strategy_parameters_rebuilds_modules_and_validates():
    settings = Settings(enabled_strategies="sentiment-bias", news_sentiment_bias="0.5")
    series = _trending_series()
    engine = StrategyEngine(settings)
    assert engine.evaluate(series, "1h").all_strategies[0].action == "BUY"

    engine.apply_strategy_parameters({"sentiment-bias": {"min_bias": 0.9}})
    assert engine.strategy_parameters == {"sentiment-bias": {"min_bias": 0.9}}
    assert engine.evaluate(series, "1h").all_strategies[0].action == "HOLD"

    # An empty set returns every strategy to its default.
    engine.apply_strategy_parameters({})
    assert engine.strategy_parameters == {}
    assert engine.evaluate(series, "1h").all_strategies[0].action == "BUY"

    with pytest.raises(ValueError, match="Unknown parameter"):
        engine.apply_strategy_parameters({"breakout": {"bad": 1}})


def test_parameterized_modules_keep_default_output_without_parameters():
    settings = Settings(enabled_strategies="trend-following,breakout,mean-reversion,sentiment-bias", news_sentiment_bias="0.5")
    series = _trending_series()
    default_engine = StrategyEngine(settings)
    explicit_engine = StrategyEngine(
        settings,
        strategy_parameters={
            "trend-following": {"min_adx": 22.0},
            "breakout": {"lookback": 40, "min_volume_z": 1.0},
            "mean-reversion": {"z_threshold": 2.0, "max_adx": 18.0},
            "sentiment-bias": {"min_bias": 0.25},
        },
    )
    for timeframe in ("1h", "4h"):
        first = default_engine.evaluate(series, timeframe)
        second = explicit_engine.evaluate(series, timeframe)
        assert first.action == second.action
        assert [(s.name, s.action, s.confidence) for s in first.all_strategies] == [
            (s.name, s.action, s.confidence) for s in second.all_strategies
        ]
