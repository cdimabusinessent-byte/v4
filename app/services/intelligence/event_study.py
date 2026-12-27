"""Historical event reactions.

For one economic event and one symbol, measure what price did in fixed
windows after the release. The study uses only candles that existed at the
run time, so a later run cannot change a past result.

Rules:

* ``as_of`` cuts the input. A candle after ``as_of`` is never read.
* A window is computed only when the data covers it: the candles must reach
  the window end and ``as_of`` must be at or after the window end.
* Price before the event is the last close at or before the event time.
* Overlapping events are flagged, never presented as a clean single reaction.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import EconomicEvent, HistoricalEventReaction

from .currency_strength import CandleReader, candle_rows

# Reaction windows in minutes: 1m, 5m, 15m, 30m, 1h, 4h, 1d.
REACTION_WINDOWS: tuple[int, ...] = (1, 5, 15, 30, 60, 240, 1440)
BASELINE_CANDLES = 20


def _stamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def candle_time(row: Sequence[Any]) -> datetime | None:
    """Read the candle open time as a UTC datetime.

    MT5 rows store epoch seconds in column 0; an ISO string or a datetime is
    also accepted.
    """
    if not row:
        return None
    raw = row[0]
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    if isinstance(raw, str):
        return _stamp(raw)
    try:
        return datetime.fromtimestamp(float(raw), tz=UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def _close(row: Sequence[Any]) -> float | None:
    try:
        return float(row[4])
    except (TypeError, ValueError, IndexError):
        return None


def _high(row: Sequence[Any]) -> float | None:
    try:
        return float(row[2])
    except (TypeError, ValueError, IndexError):
        return None


def _low(row: Sequence[Any]) -> float | None:
    try:
        return float(row[3])
    except (TypeError, ValueError, IndexError):
        return None


def _volatility(closes: Sequence[float]) -> float | None:
    """Standard deviation of close-to-close log returns."""
    values = [float(value) for value in closes if value and value > 0]
    if len(values) < 2:
        return None
    returns = [math.log(values[index] / values[index - 1]) for index in range(1, len(values))]
    if not returns:
        return None
    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / len(returns)
    return math.sqrt(variance)


def usable_candles(candles: Sequence[Sequence[Any]], as_of: datetime | None) -> list[Sequence[Any]]:
    """Drop rows that did not exist at ``as_of``. Keeps input order sorted."""
    rows: list[tuple[datetime, Sequence[Any]]] = []
    for row in candles or ():
        moment = candle_time(row)
        if moment is None:
            continue
        if as_of is not None and moment > as_of:
            continue
        rows.append((moment, row))
    rows.sort(key=lambda item: item[0])
    return [row for _, row in rows]


def compute_reactions(
    event_time: datetime,
    candles: Sequence[Sequence[Any]],
    *,
    symbol: str,
    windows: Sequence[int] = REACTION_WINDOWS,
    as_of: datetime | None = None,
    overlapping: bool = False,
    baseline_candles: int = BASELINE_CANDLES,
) -> list[dict[str, Any]]:
    """Return one reaction per window the data supports.

    A thin baseline or a window that reaches past ``as_of`` is skipped, not
    filled with zero.
    """
    moment = event_time if event_time.tzinfo else event_time.replace(tzinfo=UTC)
    cutoff = as_of or datetime.now(UTC)
    rows = usable_candles(candle_rows(candles), cutoff)
    if not rows:
        return []

    timed = [(candle_time(row), row) for row in rows]
    timed = [(stamp, row) for stamp, row in timed if stamp is not None]
    before = [(stamp, row) for stamp, row in timed if stamp <= moment]
    if not before:
        return []
    price_before = _close(before[-1][1])
    if price_before is None or price_before <= 0:
        return []

    baseline_rows = before[-(max(1, int(baseline_candles)) + 1) :]
    baseline_closes = [value for value in (_close(row) for _, row in baseline_rows) if value is not None]
    volatility_before = _volatility(baseline_closes)
    last_stamp = timed[-1][0]

    reactions: list[dict[str, Any]] = []
    for minutes in windows:
        span = max(1, int(minutes))
        window_end = moment + timedelta(minutes=span)
        if window_end > cutoff:
            # The window is not over yet. No look-ahead is possible.
            continue
        if last_stamp < window_end:
            # The data does not reach the window end.
            continue
        inside = [(stamp, row) for stamp, row in timed if moment < stamp <= window_end]
        if not inside:
            continue
        price_after = _close(inside[-1][1])
        if price_after is None:
            continue
        highs = [value for value in (_high(row) for _, row in inside) if value is not None]
        lows = [value for value in (_low(row) for _, row in inside) if value is not None]
        after_closes = [value for value in (_close(row) for _, row in inside) if value is not None]
        reactions.append(
            {
                "symbol": symbol,
                "window_minutes": span,
                "price_before": round(price_before, 8),
                "price_after": round(price_after, 8),
                "mfe": round(max(highs) - price_before, 8) if highs else None,
                "mae": round(min(lows) - price_before, 8) if lows else None,
                "volatility_before": round(volatility_before, 10) if volatility_before is not None else None,
                "volatility_after": (
                    round(_volatility([price_before, *after_closes]), 10)
                    if _volatility([price_before, *after_closes]) is not None
                    else None
                ),
                "overlapping": bool(overlapping),
                "as_of": cutoff.isoformat(),
            }
        )
    return reactions


def overlapping_event_times(
    event_time: datetime,
    other_times: Sequence[datetime],
    *,
    window_minutes: int = 60,
) -> list[datetime]:
    """Other event times close enough to share a reaction window."""
    moment = event_time if event_time.tzinfo else event_time.replace(tzinfo=UTC)
    span = timedelta(minutes=max(1, int(window_minutes)))
    found: list[datetime] = []
    for other in other_times or ():
        value = other if other.tzinfo else other.replace(tzinfo=UTC)
        if value == moment:
            continue
        if abs(value - moment) <= span:
            found.append(value)
    return found


def save_reactions(
    db: Session,
    event_id: int,
    reactions: Sequence[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> int:
    """Upsert reactions by ``(event_id, symbol, window_minutes)``. Return rows written."""
    written = 0
    stamp = now or datetime.now(UTC)
    for item in reactions:
        existing = db.scalar(
            select(HistoricalEventReaction).where(
                HistoricalEventReaction.event_id == int(event_id),
                HistoricalEventReaction.symbol == str(item["symbol"]),
                HistoricalEventReaction.window_minutes == int(item["window_minutes"]),
            )
        )
        values = {
            "price_before": item.get("price_before"),
            "price_after": item.get("price_after"),
            "mfe": item.get("mfe"),
            "mae": item.get("mae"),
            "volatility_before": item.get("volatility_before"),
            "volatility_after": item.get("volatility_after"),
            "overlapping": bool(item.get("overlapping")),
            "as_of": _stamp(item.get("as_of")) or stamp,
            "computed_at": stamp,
        }
        if existing is not None:
            for key, value in values.items():
                setattr(existing, key, value)
            written += 1
            continue
        db.add(
            HistoricalEventReaction(
                event_id=int(event_id),
                symbol=str(item["symbol"])[:40],
                window_minutes=int(item["window_minutes"]),
                **values,
            )
        )
        written += 1
    if written:
        db.commit()
    return written


async def run_event_study(
    db: Session,
    event_id: int,
    read_candles: CandleReader,
    *,
    symbol: str,
    interval: str = "1m",
    limit: int = 5000,
    windows: Sequence[int] = REACTION_WINDOWS,
    as_of: datetime | None = None,
    overlapping: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Load one event, read its candles and store the reactions.

    A missing event or a candle read error returns an error code. It never
    raises to the caller.
    """
    event = db.get(EconomicEvent, int(event_id))
    if event is None:
        return {"event_id": event_id, "symbol": symbol, "saved": 0, "windows": [], "error": "event_not_found"}
    try:
        candles = await read_candles(symbol, interval, limit)
    except Exception:  # noqa: BLE001 - a read error is missing data
        return {"event_id": event_id, "symbol": symbol, "saved": 0, "windows": [], "error": "candles_unavailable"}

    reactions = compute_reactions(
        event.scheduled_at,
        candles,
        symbol=symbol,
        windows=windows,
        as_of=as_of or now,
        overlapping=overlapping,
    )
    saved = save_reactions(db, int(event_id), reactions, now=now)
    return {
        "event_id": int(event_id),
        "symbol": symbol,
        "saved": saved,
        "windows": [int(item["window_minutes"]) for item in reactions],
        "error": None if reactions else "no_supported_window",
    }


__all__ = [
    "BASELINE_CANDLES",
    "REACTION_WINDOWS",
    "candle_time",
    "compute_reactions",
    "overlapping_event_times",
    "run_event_study",
    "save_reactions",
    "usable_candles",
]
