"""Phase 5 chart controls: server RSI chip and overlay bottom sheet."""

from __future__ import annotations

from pathlib import Path

from app.services.indicators import chart_indicators

ROOT = Path(__file__).resolve().parents[1]


def test_chart_indicators_returns_none_for_short_history_and_rsi_for_long() -> None:
    short = [
        {"time": index, "open": 1.0, "high": 1.01, "low": 0.99, "close": 1.0 + index * 0.001, "volume": 1}
        for index in range(10)
    ]
    assert chart_indicators(short) == {"rsi": None}

    rising = [
        {"time": index, "open": 1.0 + index * 0.001, "high": 1.01 + index * 0.001,
         "low": 0.99 + index * 0.001, "close": 1.0 + index * 0.001, "volume": 1}
        for index in range(30)
    ]
    value = chart_indicators(rising)["rsi"]
    assert value is not None
    assert 0 <= value <= 100


def test_chart_indicators_ignores_bad_closes() -> None:
    candles = [
        {"time": index, "close": "bad" if index == 3 else 1.0 + index * 0.001}
        for index in range(30)
    ]
    candles.append({"time": 30, "close": "nan"})
    value = chart_indicators(candles)["rsi"]
    assert value is not None
    assert 0 <= value <= 100


def test_chart_pages_include_indicator_chip_and_overlay_sheet() -> None:
    for name in ("signal_dashboard.html", "market_intelligence.html"):
        html = (ROOT / "app/templates/pages" / name).read_text(encoding="utf-8")
        assert "data-chart-rsi" in html, name
        assert "data-chart-sheet-open" in html, name
        assert 'id="chart-overlay-sheet"' in html, name
        assert 'data-chart-toggle="fvg"' in html, name
        assert 'data-chart-toggle="volume"' in html, name

    script = (ROOT / "app/static/js/chart-theme.js").read_text(encoding="utf-8")
    assert "wireOverlaySheet" in script
    assert "updateChartIndicators" in script
    assert "volumeEnabled" in script
    assert "data-chart-toggle" in script
