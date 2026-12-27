"""Shared candle cache between the MT5 worker and the web process.

The worker reads candles from MT5 and writes them here. The web process reads
them and never opens a broker session for the analysis. A missing row is a
cache miss. A row older than the maximum age is stale. Both are reported, not
filled with zero.

The table is global public data, so it stays outside the tenant rows.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import MarketCandleCache

from .currency_strength import DEFAULT_STRENGTH_SYMBOLS, candle_rows

CACHE_INTERVAL = "1h"
CACHE_LIMIT = 100
CACHE_MAX_AGE_SECONDS = 900
CACHE_REFRESH_SECONDS = 240

CandleReader = Callable[[str, str, int], Awaitable[Sequence[Any]]]


def _stamp(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _row_stamp(value: Any) -> datetime | None:
    """Read the candle open time from column 0, as UTC, or ``None``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return _stamp(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    try:
        return datetime.fromtimestamp(number, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def store_candles(
    db: Session,
    symbol: str,
    interval: str,
    candles: Sequence[Any],
    *,
    provider: str = "",
    now: datetime | None = None,
) -> bool:
    """Write one candle series. Return True when a row was written.

    Empty candles never overwrite a good row, so a failed read does not erase
    usable data.
    """
    rows = candle_rows(candles)
    if not rows:
        return False
    stamp = _stamp(now)
    times = [moment for moment in (_row_stamp(row[0]) for row in rows) if moment is not None]
    payload = json.dumps(rows)
    existing = db.scalar(
        select(MarketCandleCache).where(
            MarketCandleCache.symbol == str(symbol)[:40],
            MarketCandleCache.interval == str(interval)[:8],
        )
    )
    if existing is None:
        db.add(
            MarketCandleCache(
                symbol=str(symbol)[:40],
                interval=str(interval)[:8],
                provider=str(provider or "")[:20],
                bars=len(rows),
                payload_json=payload,
                first_candle_at=min(times) if times else None,
                last_candle_at=max(times) if times else None,
                as_of=stamp,
                updated_at=stamp,
            )
        )
    else:
        existing.provider = str(provider or "")[:20]
        existing.bars = len(rows)
        existing.payload_json = payload
        existing.first_candle_at = min(times) if times else None
        existing.last_candle_at = max(times) if times else None
        existing.as_of = stamp
        existing.updated_at = stamp
        db.add(existing)
    db.commit()
    return True


def load_candles(
    db: Session,
    symbol: str,
    interval: str,
    *,
    max_age_seconds: int = CACHE_MAX_AGE_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read one cached series and say if it is usable.

    Returns ``ok``, ``reason`` (``cache_miss`` or ``cache_stale`` when not
    usable), ``candles``, ``as_of`` and ``age_seconds``.
    """
    stamp = _stamp(now)
    row = db.scalar(
        select(MarketCandleCache).where(
            MarketCandleCache.symbol == str(symbol)[:40],
            MarketCandleCache.interval == str(interval)[:8],
        )
    )
    if row is None:
        return {"ok": False, "reason": "cache_miss", "candles": [], "as_of": None, "age_seconds": None}
    written = _stamp(row.as_of)
    age = (stamp - written).total_seconds()
    payload: list[Any] = []
    try:
        parsed = json.loads(row.payload_json or "[]")
        if isinstance(parsed, list):
            payload = parsed
    except ValueError:
        payload = []
    if not payload:
        return {"ok": False, "reason": "cache_miss", "candles": [], "as_of": written.isoformat(), "age_seconds": age}
    limit = max(1, int(max_age_seconds))
    if age > limit:
        return {
            "ok": False,
            "reason": "cache_stale",
            "candles": payload,
            "as_of": written.isoformat(),
            "age_seconds": age,
        }
    return {"ok": True, "reason": None, "candles": payload, "as_of": written.isoformat(), "age_seconds": age}


class CachedCandleReader:
    """Candle reader that reads the cache first.

    A fresh row is used. A missing or stale row goes to the optional live
    fallback. With no fallback the pair is reported as missing and the pass
    keeps going. ``stats`` counts what happened for the refresh summary.
    """

    def __init__(
        self,
        db: Session,
        *,
        max_age_seconds: int = CACHE_MAX_AGE_SECONDS,
        fallback: CandleReader | None = None,
        now: datetime | None = None,
    ):
        self.db = db
        self.max_age_seconds = max(1, int(max_age_seconds))
        self.fallback = fallback
        self.now = now
        self.stats: dict[str, Any] = {
            "fresh": 0,
            "missed": 0,
            "stale": 0,
            "live": 0,
            "unavailable": 0,
            "oldest_age_seconds": None,
        }

    def _note_age(self, age: float | None) -> None:
        if age is None:
            return
        current = self.stats["oldest_age_seconds"]
        if current is None or age > current:
            self.stats["oldest_age_seconds"] = round(age, 1)

    async def __call__(self, symbol: str, interval: str, limit: int) -> Sequence[Any]:
        loaded = load_candles(
            self.db,
            symbol,
            interval,
            max_age_seconds=self.max_age_seconds,
            now=self.now,
        )
        self._note_age(loaded["age_seconds"])
        if loaded["ok"]:
            self.stats["fresh"] += 1
            return loaded["candles"]
        self.stats["missed" if loaded["reason"] == "cache_miss" else "stale"] += 1
        if self.fallback is not None:
            # A live read error is not hidden here. The caller counts it as a
            # failed pair and its failure streak can stop a dead provider.
            candles = await self.fallback(symbol, interval, limit)
            self.stats["live"] += 1
            return candles
        self.stats["unavailable"] += 1
        return []


def build_cached_reader(
    db: Session,
    settings: Any,
    *,
    fallback: CandleReader | None = None,
    now: datetime | None = None,
) -> CachedCandleReader:
    """Build the reader used by one refresh pass."""
    max_age = int(getattr(settings, "intelligence_candle_cache_max_age_seconds", CACHE_MAX_AGE_SECONDS) or CACHE_MAX_AGE_SECONDS)
    return CachedCandleReader(db, max_age_seconds=max_age, fallback=fallback, now=now)


async def refresh_candle_cache(
    db: Session,
    settings: Any,
    read_candles: CandleReader,
    *,
    symbols: Sequence[str] | None = None,
    intervals: Sequence[str] | None = None,
    interval: str = CACHE_INTERVAL,
    limit: int = CACHE_LIMIT,
    provider: str = "mt5",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Worker side: read each pair and interval and write the cache.

    One bad pair never stops the write. An empty read leaves the old row in
    place. ``intervals`` (when given) replaces the single ``interval``.
    """
    stamp = _stamp(now)
    pairs = tuple(symbols or DEFAULT_STRENGTH_SYMBOLS)
    ivs = tuple(intervals if intervals is not None else (interval,))
    stored = 0
    failed: list[str] = []
    total = 0
    for iv in ivs:
        for symbol in pairs:
            total += 1
            try:
                candles = await read_candles(symbol, iv, limit)
            except Exception:  # noqa: BLE001 - a read error is missing data
                failed.append(symbol)
                continue
            if store_candles(db, symbol, iv, candles, provider=provider, now=stamp):
                stored += 1
            else:
                failed.append(symbol)
    primary = ivs[0] if ivs else interval
    return {
        "pairs": total,
        "stored": stored,
        "failed": failed,
        "interval": primary,
        "intervals": list(ivs),
    }


def candle_cache_status(
    db: Session,
    *,
    max_age_seconds: int = CACHE_MAX_AGE_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Summarise the shared candle cache for an operator status view.

    Reports row counts, fresh vs stale rows, the oldest age and the latest
    write time. A stuck or stale cache shows up here without reading logs.
    """
    stamp = _stamp(now)
    limit = max(1, int(max_age_seconds))
    rows = db.scalars(select(MarketCandleCache)).all()
    fresh = 0
    stale = 0
    oldest_age: float | None = None
    latest: datetime | None = None
    for row in rows:
        written = _stamp(row.as_of) if row.as_of is not None else _stamp(row.updated_at)
        age = (stamp - written).total_seconds()
        if age <= limit:
            fresh += 1
        else:
            stale += 1
        if oldest_age is None or age > oldest_age:
            oldest_age = age
        if latest is None or written > latest:
            latest = written
    return {
        "rows": len(rows),
        "fresh": fresh,
        "stale": stale,
        "oldest_age_seconds": round(oldest_age, 1) if oldest_age is not None else None,
        "latest_as_of": latest.isoformat() if latest is not None else None,
    }


def cache_expiry(minutes: int) -> datetime:
    """Helper for a caller that wants an explicit expiry time."""
    return datetime.now(UTC) + timedelta(minutes=max(1, int(minutes)))


__all__ = [
    "CACHE_INTERVAL",
    "CACHE_LIMIT",
    "CACHE_MAX_AGE_SECONDS",
    "CACHE_REFRESH_SECONDS",
    "CachedCandleReader",
    "build_cached_reader",
    "cache_expiry",
    "load_candles",
    "refresh_candle_cache",
    "store_candles",
    "candle_cache_status",
]
