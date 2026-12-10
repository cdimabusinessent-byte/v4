"""Each timeframe analyzer lives in its own module; the factory builds all six."""

from __future__ import annotations

import importlib

import pytest

from app.config import Settings
from app.domain.analysis.timeframes import (
    TimeframeAnalyzer1d,
    TimeframeAnalyzer1h,
    TimeframeAnalyzer1m,
    TimeframeAnalyzer15m,
    TimeframeAnalyzer4h,
    TimeframeAnalyzer5m,
)
from app.domain.analysis.timeframes.base import TimeframeAnalyzerFactory

EXPECTED = {
    "1m": ("analyzer_1m", "TimeframeAnalyzer1m", TimeframeAnalyzer1m, 60, 0.35),
    "5m": ("analyzer_5m", "TimeframeAnalyzer5m", TimeframeAnalyzer5m, 300, 0.55),
    "15m": ("analyzer_15m", "TimeframeAnalyzer15m", TimeframeAnalyzer15m, 900, 0.9),
    "1h": ("analyzer_1h", "TimeframeAnalyzer1h", TimeframeAnalyzer1h, 3600, 1.35),
    "4h": ("analyzer_4h", "TimeframeAnalyzer4h", TimeframeAnalyzer4h, 14400, 1.8),
    "1d": ("analyzer_1d", "TimeframeAnalyzer1d", TimeframeAnalyzer1d, 86400, 2.2),
}


def test_factory_returns_six_distinct_types() -> None:
    built = {
        timeframe: type(TimeframeAnalyzerFactory.create_analyzer(timeframe, Settings(), None, None))
        for timeframe in TimeframeAnalyzerFactory.TIMEFRAMES
    }

    assert sorted(built) == sorted(EXPECTED)
    assert len(set(built.values())) == 6
    for timeframe, (_, _, expected_class, _, _) in EXPECTED.items():
        assert built[timeframe] is expected_class


@pytest.mark.parametrize("timeframe", sorted(EXPECTED))
def test_module_exposes_its_class(timeframe: str) -> None:
    module_name, class_name, expected_class, _, _ = EXPECTED[timeframe]
    module = importlib.import_module(f"app.domain.analysis.timeframes.{module_name}")

    assert getattr(module, class_name) is expected_class


@pytest.mark.parametrize("timeframe", sorted(EXPECTED))
def test_analyzer_metadata(timeframe: str) -> None:
    _, _, _, seconds, weight = EXPECTED[timeframe]
    analyzer = TimeframeAnalyzerFactory.create_analyzer(timeframe, Settings(), None, None)

    assert analyzer.timeframe == timeframe
    assert analyzer._get_timeframe_seconds() == seconds
    assert analyzer.weight == pytest.approx(weight)


def test_unknown_timeframe_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown timeframe"):
        TimeframeAnalyzerFactory.create_analyzer("2h", Settings(), None, None)
