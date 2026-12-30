"""Server-side pair correlation for open exposure symbols.

The measurement uses stored hourly candles from the shared candle cache
(global public data). It never opens a broker session and never invents a
value: a pair with too little aligned history stays ``None`` with a reason.
The matrix uses simple close-to-close returns.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import MarketCandleCache

MIN_OBSERVATIONS = 20


def _stamp(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _series_for_symbol(db: Session, symbol: str, interval: str | None) -> dict[str, Any]:
    rows = db.scalars(
        select(MarketCandleCache).where(MarketCandleCache.symbol == str(symbol)[:40])
    ).all()
    if not rows:
        return {"closes": {}, "interval": None, "as_of": None}
    if interval:
        wanted = str(interval).lower()
        matches = [row for row in rows if str(row.interval or "").lower() == wanted]
        if matches:
            rows = matches
    rows = sorted(rows, key=lambda row: int(row.bars or 0), reverse=True)
    row = rows[0]
    try:
        payload = json.loads(row.payload_json or "[]")
    except ValueError:
        payload = []
    closes: dict[str, float] = {}
    for item in payload if isinstance(payload, list) else []:
        if isinstance(item, dict):
            key = item.get("time")
            value = item.get("close")
        elif isinstance(item, (list, tuple)) and len(item) >= 5:
            key = item[0]
            value = item[4]
        else:
            continue
        if key is None:
            continue
        try:
            close = float(value)
        except (TypeError, ValueError):
            continue
        if close <= 0:
            continue
        closes[str(key)] = close
    return {"closes": closes, "interval": str(row.interval or ""), "as_of": _stamp(row.as_of)}


def _ordered(keys: set[str]) -> list[str]:
    def sort_key(value: str) -> tuple[int, float | str]:
        try:
            return (0, float(value))
        except (TypeError, ValueError):
            return (1, value)

    return sorted(keys, key=sort_key)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    count = len(xs)
    if count < 2:
        return None
    mean_x = sum(xs) / count
    mean_y = sum(ys) / count
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    dy = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return None
    return numerator / (dx * dy)


def measure_correlation(
    db: Session,
    symbols: list[str],
    *,
    interval: str | None = None,
    min_observations: int = MIN_OBSERVATIONS,
) -> dict[str, Any]:
    """Return a correlation matrix for the given symbols from stored candles.

    The result always has ``symbols``, ``values`` (pair -> value or None),
    ``observations``, ``min_observations``, ``interval``, ``as_of`` and
    ``reason``. ``reason`` is ``None`` only when every pair has a measured
    value. The diagonal is always 1.0.
    """
    cleaned = list(dict.fromkeys(str(item).strip() for item in symbols if str(item).strip()))
    values: dict[str, dict[str, float | None]] = {
        left: {right: (1.0 if left == right else None) for right in cleaned}
        for left in cleaned
    }
    base: dict[str, Any] = {
        "symbols": cleaned,
        "values": values,
        "observations": 0,
        "min_observations": int(min_observations),
        "interval": None,
        "as_of": None,
        "reason": None,
    }
    if len(cleaned) < 2:
        base["reason"] = "Need at least two open exposure symbols to measure a pair."
        return base

    series: dict[str, dict[str, float]] = {}
    missing: list[str] = []
    intervals: set[str] = set()
    stamps: list[datetime] = []
    for symbol in cleaned:
        found = _series_for_symbol(db, symbol, interval)
        if not found["closes"]:
            missing.append(symbol)
            continue
        series[symbol] = found["closes"]
        if found["interval"]:
            intervals.add(found["interval"])
        if found["as_of"] is not None:
            stamps.append(found["as_of"])
    if missing:
        base["reason"] = (
            "No stored candles for " + ", ".join(missing) + ". Correlation stays blank."
        )
        return base

    common = _ordered(set.intersection(*(set(item) for item in series.values())))
    base["observations"] = max(0, len(common) - 1)
    base["interval"] = sorted(intervals)[0] if len(intervals) == 1 else (intervals.pop() if intervals else None)
    base["as_of"] = max(stamps).isoformat() if stamps else None
    if base["observations"] < min_observations:
        base["reason"] = (
            f"Need at least {min_observations} aligned returns; found {base['observations']}."
        )
        return base

    returns: dict[str, list[float | None]] = {}
    for symbol in cleaned:
        closes = [series[symbol][key] for key in common]
        series_returns: list[float | None] = []
        for previous, current in zip(closes, closes[1:]):
            series_returns.append((current / previous) - 1.0 if previous > 0 else None)
        returns[symbol] = series_returns

    unmeasured: list[str] = []
    for index, left in enumerate(cleaned):
        for right in cleaned[index + 1 :]:
            pairs = [
                (a, b)
                for a, b in zip(returns[left], returns[right])
                if a is not None and b is not None
            ]
            if len(pairs) < min_observations:
                unmeasured.append(f"{left}/{right}")
                continue
            value = _pearson([a for a, _ in pairs], [b for _, b in pairs])
            if value is None:
                unmeasured.append(f"{left}/{right}")
                continue
            rounded = round(float(value), 4)
            values[left][right] = rounded
            values[right][left] = rounded
    if unmeasured:
        base["reason"] = "Flat or thin returns for " + ", ".join(unmeasured) + "."
    return base
