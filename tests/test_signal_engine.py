"""Tests for the signal engine layer (direction + confidence + abstention)."""

from __future__ import annotations

import math
import random

import pytest

from app.domain.strategy.signal_engine import (
    FEATURE_NAMES,
    MIN_BARS,
    SignalCandles,
    SignalEngine,
    extract_features,
)


def make_candles(n: int, seed: int = 1, drift: float = 0.0002, vol: float = 0.0012) -> SignalCandles:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    times = [1_700_000_000 + i * 3600 for i in range(n)]
    return SignalCandles(opens=opens, highs=highs, lows=lows, closes=closes, volumes=volumes, times=times)


def test_extract_features_needs_enough_history() -> None:
    candles = make_candles(MIN_BARS - 1)
    assert extract_features(candles) is None


def test_extract_features_returns_finite_vector_of_expected_length() -> None:
    candles = make_candles(MIN_BARS + 20)
    features = extract_features(candles)
    assert features is not None
    assert len(features) == len(FEATURE_NAMES)
    assert all(math.isfinite(value) for value in features)


def test_engine_abstains_without_a_scorer() -> None:
    engine = SignalEngine()
    result = engine.evaluate(make_candles(MIN_BARS + 10))
    assert result.direction == "flat"
    assert result.confidence == 0.0
    assert "scorer" in result.reason.lower()


def test_engine_abstains_on_short_history() -> None:
    engine = SignalEngine(scorer=lambda _f: {"long": 0.9, "short": 0.1})
    result = engine.evaluate(make_candles(MIN_BARS - 1))
    assert result.direction == "flat"
    assert result.confidence == 0.0
    assert "history" in result.reason.lower()


def test_engine_returns_long_with_confidence() -> None:
    engine = SignalEngine(scorer=lambda _f: {"long": 0.8, "short": 0.2}, min_confidence=0.55)
    result = engine.evaluate(make_candles(MIN_BARS + 10))
    assert result.direction == "long"
    assert result.confidence == pytest.approx(0.8)


def test_engine_returns_short_with_confidence() -> None:
    engine = SignalEngine(scorer=lambda _f: {"long": 0.2, "short": 0.75}, min_confidence=0.55)
    result = engine.evaluate(make_candles(MIN_BARS + 10))
    assert result.direction == "short"
    assert result.confidence == pytest.approx(0.75)


def test_engine_abstains_below_min_confidence() -> None:
    engine = SignalEngine(scorer=lambda _f: {"long": 0.52, "short": 0.48}, min_confidence=0.55)
    result = engine.evaluate(make_candles(MIN_BARS + 10))
    assert result.direction == "flat"
    assert result.confidence == pytest.approx(0.52)
    assert "abstain" in result.reason.lower()


def test_engine_rejects_invalid_min_confidence() -> None:
    with pytest.raises(ValueError):
        SignalEngine(min_confidence=0.0)
    with pytest.raises(ValueError):
        SignalEngine(min_confidence=1.5)


