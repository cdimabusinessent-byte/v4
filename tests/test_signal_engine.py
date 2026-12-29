"""Tests for the signal engine layer (direction + confidence + abstention)."""

from __future__ import annotations

import math
import pickle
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


class _LegacyModel44:
    """Old model file: 44 inputs and no saved feature names."""

    n_features_in_ = 44
    classes_ = ["long", "short"]

    def predict_proba(self, rows):
        row = rows[0]
        if len(row) != 44:
            raise ValueError(f"expected 44 inputs, got {len(row)}")
        return [[0.8, 0.2]]


def test_extract_features_needs_enough_history() -> None:
    candles = make_candles(MIN_BARS - 1)
    assert extract_features(candles) is None


def test_extract_features_returns_finite_vector_of_expected_length() -> None:
    candles = make_candles(MIN_BARS + 20)
    features = extract_features(candles)
    assert features is not None
    assert len(features) == len(FEATURE_NAMES)
    assert all(math.isfinite(value) for value in features)


def test_old_model_without_feature_names_still_loads_and_predicts(tmp_path) -> None:
    from app.domain.strategy.feature_engineering import LEGACY_FEATURE_NAMES
    from app.domain.strategy.signal_engine import load_signal_scorer

    assert len(LEGACY_FEATURE_NAMES) == 44
    assert "zlema_trend" not in LEGACY_FEATURE_NAMES
    assert "zlema_dist_atr" not in LEGACY_FEATURE_NAMES

    model_path = tmp_path / "old_model.pkl"
    model_path.write_bytes(pickle.dumps(_LegacyModel44()))
    scorer = load_signal_scorer(model_path)
    assert scorer is not None

    engine = SignalEngine(scorer=scorer, min_confidence=0.45)
    result = engine.evaluate(make_candles(MIN_BARS + 20))
    assert result.direction == "long"
    assert result.confidence == pytest.approx(0.8)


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


def test_engine_rejects_invalid_engine_key() -> None:
    with pytest.raises(ValueError):
        SignalEngine(engine_key="bogus")


def _signal_candles(closes: list[float]) -> SignalCandles:
    n = len(closes)
    highs = [c + 0.001 for c in closes]
    lows = [c - 0.001 for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 for _ in closes]
    times = [1_700_000_000 + i * 3600 for i in range(n)]
    return SignalCandles(opens=opens, highs=highs, lows=lows, closes=closes, volumes=volumes, times=times)


def test_rsi_branch_oversold_returns_long() -> None:
    closes = [100.0] * (MIN_BARS - 14) + [100.0 - i for i in range(1, 15)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="rsi", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "long"
    assert result.confidence >= 0.45
    assert "oversold" in result.reason.lower()


def test_rsi_branch_overbought_returns_short() -> None:
    closes = [100.0] * (MIN_BARS - 14) + [100.0 + i for i in range(1, 15)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="rsi", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "short"
    assert result.confidence >= 0.45
    assert "overbought" in result.reason.lower()


def test_rsi_branch_neutral_returns_flat() -> None:
    closes = [100.0 + (0.01 if i % 2 == 0 else -0.01) for i in range(MIN_BARS)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="rsi", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "flat"
    assert "neutral" in result.reason.lower()


def test_ema_branch_fast_above_slow_returns_long() -> None:
    closes = [100.0 + i * 0.1 for i in range(MIN_BARS)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="ema", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "long"
    assert result.confidence >= 0.45
    assert "above" in result.reason.lower()


def test_ema_branch_fast_below_slow_returns_short() -> None:
    closes = [200.0 - i * 0.1 for i in range(MIN_BARS)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="ema", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "short"
    assert result.confidence >= 0.45
    assert "below" in result.reason.lower()


def test_ema_branch_flat_returns_flat() -> None:
    closes = [100.0 for _ in range(MIN_BARS)]
    candles = _signal_candles(closes)
    engine = SignalEngine(engine_key="ema", min_confidence=0.45)
    result = engine.evaluate(candles)
    assert result.direction == "flat"
    assert "flat" in result.reason.lower()


def test_rsi_and_ema_abstain_on_short_history() -> None:
    candles = _signal_candles([100.0] * (MIN_BARS - 1))
    for key in ("rsi", "ema"):
        engine = SignalEngine(engine_key=key, min_confidence=0.45)
        result = engine.evaluate(candles)
        assert result.direction == "flat"
        assert result.confidence == 0.0


def test_zlema_features_stay_neutral_before_warmup() -> None:
    from app.domain.strategy.feature_engineering import ZLEMA_WARMUP, compute_feature_matrix

    # Calm rising series, still inside the 280-bar band warmup.
    n = ZLEMA_WARMUP - 1
    closes = [100.0 + i * 0.05 for i in range(n)]
    highs = [c + 0.01 for c in closes]
    lows = [c - 0.01 for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0] * n
    times = [1_700_000_000 + i * 3600 for i in range(n)]
    matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    trend_idx = FEATURE_NAMES.index("zlema_trend")
    dist_idx = FEATURE_NAMES.index("zlema_dist_atr")
    for i in range(MIN_BARS - 1, n):
        assert matrix[i][trend_idx] == 0.0
        assert matrix[i][dist_idx] == 0.0


def test_zlema_features_are_causal_and_use_future_bars_only_later() -> None:
    from app.domain.strategy.feature_engineering import ZLEMA_WARMUP, compute_feature_matrix

    r = random.Random(7)
    n = ZLEMA_WARMUP + 40
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + 0.0004 + r.gauss(0, 0.001)))
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0] * n
    times = [1_700_000_000 + i * 3600 for i in range(n)]

    short = compute_feature_matrix(opens[: n - 5], highs[: n - 5], lows[: n - 5], closes[: n - 5], volumes[: n - 5], times[: n - 5])
    full = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    for i in range(MIN_BARS - 1, n - 5):
        assert full[i] == pytest.approx(short[i])
    trend_idx = FEATURE_NAMES.index("zlema_trend")
    dist_idx = FEATURE_NAMES.index("zlema_dist_atr")
    assert all(full[i][trend_idx] in (-1.0, 0.0, 1.0) for i in range(ZLEMA_WARMUP, n))
    assert all(math.isfinite(full[i][dist_idx]) for i in range(ZLEMA_WARMUP, n))


