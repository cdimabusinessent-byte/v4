"""Phase 1 regime classifier: accuracy, stability and engine wiring."""

from __future__ import annotations

import random
from collections import Counter

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.regime import RegimeClassifier


def trend_segment(n: int, seed: int, drift: float, start: float) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [start]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, 0.0012)))
    highs = [c * (1 + abs(r.gauss(0, 0.0006))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, 0.0006))) for c in closes]
    volumes = [100.0 + r.random() * 30 for _ in closes]
    return {"closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def range_segment(n: int, seed: int, start: float) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [start]
    for _ in range(n - 1):
        closes.append(start + 0.9 * (closes[-1] - start) + r.gauss(0, 0.05))
    highs = [c + 0.03 for c in closes]
    lows = [c - 0.03 for c in closes]
    volumes = [100.0 + r.random() * 30 for _ in closes]
    return {"closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def window(series: dict[str, list[float]], index: int) -> dict[str, list[float]]:
    return {key: values[: index + 1] for key, values in series.items()}


def concat(parts: list[dict[str, list[float]]]) -> dict[str, list[float]]:
    combined: dict[str, list[float]] = {"closes": [], "highs": [], "lows": [], "volumes": []}
    for part in parts:
        for key in combined:
            combined[key].extend(part[key])
    return combined


def test_trend_series_is_labelled_trend_with_a_side() -> None:
    classifier = RegimeClassifier()
    series = trend_segment(200, 11, 0.0008, 100.0)

    state = classifier.classify(window(series, 199))

    assert state.label == "trend"
    assert state.trend_side == "up"
    assert state.adx >= classifier.TREND_ADX


def test_mean_reverting_series_is_labelled_range() -> None:
    classifier = RegimeClassifier()
    series = range_segment(200, 12, 100.0)

    labels = Counter(classifier.classify(window(series, index)).label for index in range(120, 200))

    assert labels["range"] >= 70


def test_random_walk_is_rarely_trend() -> None:
    classifier = RegimeClassifier()
    series = trend_segment(240, 1, 0.0, 100.0)

    labels = Counter(classifier.classify(window(series, index)).label for index in range(60, 240))

    assert labels["trend"] <= 5


def test_label_needs_two_bars_to_change() -> None:
    classifier = RegimeClassifier()
    series = trend_segment(200, 11, 0.0008, 100.0)

    first = classifier.classify(window(series, 180))
    second = classifier.classify(window(series, 181))

    assert first.label == second.label == "trend"


def test_accuracy_and_stability_gate() -> None:
    classifier = RegimeClassifier()
    segments = [
        ("trend", trend_segment(140, 11, 0.0008, 100.0)),
        ("range", range_segment(140, 12, 118.0)),
        ("trend", trend_segment(140, 13, -0.0008, 118.0)),
        ("range", range_segment(140, 14, 120.0)),
    ]
    series = concat([item[1] for item in segments])

    labels = [classifier.classify(window(series, index)).label for index in range(60, len(series["closes"]))]

    expected: list[str | None] = []
    for label, part in segments:
        expected.extend([label] * len(part["closes"]))
    for start in range(0, len(expected), 140):
        for index in range(start, min(start + 50, len(expected))):
            expected[index] = None

    pairs = [(label, want) for label, want in zip(labels, expected[60:]) if want]
    hits = sum(1 for label, want in pairs if label == want)
    assert hits / len(pairs) >= 0.80

    settled = [label for label in labels if label != "transitional"]
    flips = sum(1 for left, right in zip(settled, settled[1:]) if left != right)
    assert 100 * flips / len(settled) <= 5.0


def test_engine_reports_the_classifier_label() -> None:
    engine = StrategyEngine(Settings())
    series = trend_segment(200, 11, 0.0008, 100.0)

    decision = engine.evaluate(window(series, 199), "1h")
    state = engine.regime_classifier.classify(window(series, 199))

    assert decision.regime == state.label
