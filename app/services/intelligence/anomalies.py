"""Anomaly detection with rolling robust baselines.

Fixed thresholds create alert floods and miss quiet conditions. Each check
compares the newest value with the median and MAD of a rolling window, so the
same code works in calm and busy markets.

Every result carries its measurements, threshold, baseline window, severity,
confidence, detection time and expiry. An anomaly with no expiry is a bug.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Sequence

MIN_BASELINE = 10
Z_WARNING = 2.5
Z_HIGH = 4.0
Z_CRITICAL = 6.0


def median(values: Sequence[float]) -> float | None:
    clean = sorted(float(value) for value in values if value is not None)
    if not clean:
        return None
    middle = len(clean) // 2
    if len(clean) % 2:
        return clean[middle]
    return (clean[middle - 1] + clean[middle]) / 2.0


def mad(values: Sequence[float], centre: float | None = None) -> float | None:
    """Median absolute deviation. Scaled by 1.4826 to compare with sigma."""
    centre_value = centre if centre is not None else median(values)
    if centre_value is None:
        return None
    deviations = [abs(float(value) - centre_value) for value in values if value is not None]
    if not deviations:
        return None
    spread = median(deviations)
    if spread is None:
        return None
    return spread * 1.4826


def robust_z(value: float | None, baseline: Sequence[float]) -> float | None:
    """Z-score against a robust baseline. ``None`` for thin or flat windows."""
    if value is None:
        return None
    clean = [float(item) for item in baseline if item is not None]
    if len(clean) < MIN_BASELINE:
        return None
    centre = median(clean)
    spread = mad(clean, centre)
    if centre is None or spread is None or spread <= 1e-12:
        return None
    return (float(value) - centre) / spread


def severity_for(z_score: float) -> str:
    magnitude = abs(z_score)
    if magnitude >= Z_CRITICAL:
        return "critical"
    if magnitude >= Z_HIGH:
        return "high"
    if magnitude >= Z_WARNING:
        return "medium"
    return "low"


def confidence_for(z_score: float) -> float:
    return round(max(0.0, min(0.99, abs(z_score) / Z_CRITICAL)), 4)


def _closes(candles: Sequence[Sequence[Any]]) -> list[float]:
    closes: list[float] = []
    for row in candles or ():
        try:
            closes.append(float(row[4]))
        except (TypeError, ValueError, IndexError):
            continue
    return closes


def true_ranges(candles: Sequence[Sequence[Any]]) -> list[float]:
    """True range per candle. The first candle uses its own range."""
    ranges: list[float] = []
    previous_close: float | None = None
    for row in candles or ():
        try:
            high, low = float(row[2]), float(row[3])
        except (TypeError, ValueError, IndexError):
            continue
        if previous_close is None:
            ranges.append(high - low)
        else:
            ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
        try:
            previous_close = float(row[4])
        except (TypeError, ValueError, IndexError):
            previous_close = None
    return ranges


def body_sizes(candles: Sequence[Sequence[Any]]) -> list[float]:
    bodies: list[float] = []
    for row in candles or ():
        try:
            bodies.append(abs(float(row[4]) - float(row[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return bodies


def range_sizes(candles: Sequence[Sequence[Any]]) -> list[float]:
    ranges: list[float] = []
    for row in candles or ():
        try:
            ranges.append(float(row[2]) - float(row[3]))
        except (TypeError, ValueError, IndexError):
            continue
    return ranges


def volumes(candles: Sequence[Sequence[Any]]) -> list[float]:
    """Tick volume from column 5 when present."""
    result: list[float] = []
    for row in candles or ():
        if len(row) < 6:
            continue
        try:
            result.append(float(row[5]))
        except (TypeError, ValueError):
            continue
    return result


def anomaly_bucket(detected_at: datetime, cooldown_minutes: int) -> str:
    """Time bucket used by the dedupe key and the cooldown."""
    minutes = max(1, int(cooldown_minutes))
    stamp = detected_at.astimezone(UTC)
    bucket_minute = (stamp.minute // minutes) * minutes
    return stamp.replace(minute=bucket_minute, second=0, microsecond=0).strftime("%Y%m%dT%H%M")


def _detection(
    *,
    kind: str,
    symbol: str,
    timeframe: str,
    z_score: float,
    value: float,
    baseline: Sequence[float],
    window: int,
    detected_at: datetime,
    expires_minutes: int,
    cooldown_minutes: int,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    centre = median(baseline)
    spread = mad(baseline, centre)
    measurements = {
        "value": round(float(value), 6),
        "baseline_median": round(float(centre), 6) if centre is not None else None,
        "baseline_mad": round(float(spread), 6) if spread is not None else None,
        "z_score": round(z_score, 4),
        "baseline_points": len([item for item in baseline if item is not None]),
    }
    if extra:
        measurements.update(extra)
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "kind": kind,
        "severity": severity_for(z_score),
        "confidence": confidence_for(z_score),
        "threshold": Z_WARNING,
        "baseline_window": max(int(window), MIN_BASELINE),
        "measurements": measurements,
        "detected_at": detected_at.isoformat(),
        "expires_at": (detected_at + timedelta(minutes=max(1, expires_minutes))).isoformat(),
        "bucket": anomaly_bucket(detected_at, cooldown_minutes),
    }


def detect_anomalies(
    candles: Sequence[Sequence[Any]],
    *,
    symbol: str,
    timeframe: str = "1h",
    spreads: Sequence[float] | None = None,
    window: int = 50,
    detected_at: datetime | None = None,
    expires_minutes: int = 60,
    cooldown_minutes: int = 30,
) -> list[dict[str, Any]]:
    """Run the candle checks against one candle series.

    Checks: volatility (true range), body, range and volume, plus spread when
    the caller passes it. The newest value is compared with the window before
    it, so the series itself is never part of its own baseline.
    """
    stamp = detected_at or datetime.now(UTC)
    results: list[dict[str, Any]] = []
    checks = (
        ("volatility", true_ranges(candles)),
        ("candle_body", body_sizes(candles)),
        ("candle_range", range_sizes(candles)),
        ("volume", volumes(candles)),
    )
    for kind, series in checks:
        if len(series) < MIN_BASELINE + 1:
            continue
        baseline = series[-(min(window, len(series) - 1) + 1) : -1]
        value = series[-1]
        z_score = robust_z(value, baseline)
        if z_score is None or abs(z_score) < Z_WARNING:
            continue
        results.append(
            _detection(
                kind=kind,
                symbol=symbol,
                timeframe=timeframe,
                z_score=z_score,
                value=value,
                baseline=baseline,
                window=window,
                detected_at=stamp,
                expires_minutes=expires_minutes,
                cooldown_minutes=cooldown_minutes,
            )
        )

    if spreads is not None and len(spreads) >= MIN_BASELINE + 1:
        clean = [float(value) for value in spreads if value is not None]
        baseline = clean[-(min(window, len(clean) - 1) + 1) : -1]
        z_score = robust_z(clean[-1], baseline)
        if z_score is not None and abs(z_score) >= Z_WARNING:
            results.append(
                _detection(
                    kind="spread",
                    symbol=symbol,
                    timeframe=timeframe,
                    z_score=z_score,
                    value=clean[-1],
                    baseline=baseline,
                    window=window,
                    detected_at=stamp,
                    expires_minutes=expires_minutes,
                    cooldown_minutes=cooldown_minutes,
                )
            )
    return results


__all__ = [
    "MIN_BASELINE",
    "Z_CRITICAL",
    "Z_HIGH",
    "Z_WARNING",
    "anomaly_bucket",
    "body_sizes",
    "confidence_for",
    "detect_anomalies",
    "mad",
    "median",
    "range_sizes",
    "robust_z",
    "severity_for",
    "true_ranges",
    "volumes",
]
