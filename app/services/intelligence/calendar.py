"""Manual economic calendar import.

The first calendar provider is a CSV file an operator uploads. It needs no
paid API and no network call. A later provider adapter writes the same rows.

Required columns: ``external_id,title,currency,scheduled_at``.
Optional columns: ``country,category,importance,actual,forecast,previous,
revised_previous,status,source_url``.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import EconomicEvent

from .contracts import EVENT_STATUSES, IMPORTANCE_LEVELS

REQUIRED_COLUMNS = ("external_id", "title", "currency", "scheduled_at")
OPTIONAL_COLUMNS = (
    "country",
    "category",
    "importance",
    "actual",
    "forecast",
    "previous",
    "revised_previous",
    "status",
    "source_url",
)


def _number(value: str | None) -> float | None:
    text = str(value or "").strip().replace(",", "").replace("%", "")
    if text in {"", "-", "—", "N/A", "n/a"}:
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise ValueError(f"Not a number: {value!r}") from exc


def _different(current: Any, value: Any) -> bool:
    if isinstance(value, datetime):
        current_at = current if getattr(current, "tzinfo", None) else current.replace(tzinfo=UTC)
        return current_at != value
    return current != value


def _when(value: str | None) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("scheduled_at is required")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Not an ISO timestamp: {value!r}") from exc
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def import_calendar_csv(db: Session, text: str, *, provider: str = "manual") -> dict[str, Any]:
    """Upsert calendar rows from CSV. Returns created, updated and skipped counts."""
    stream = io.StringIO(text.lstrip("\ufeff"))
    reader = csv.DictReader(stream)
    if reader.fieldnames is None:
        raise ValueError("Calendar CSV has no header row.")
    columns = {str(name).strip().lower() for name in reader.fieldnames if name}
    missing = [name for name in REQUIRED_COLUMNS if name not in columns]
    if missing:
        raise ValueError(f"Calendar CSV is missing columns: {', '.join(missing)}")

    created = 0
    updated = 0
    skipped = 0
    for line_number, raw in enumerate(reader, start=2):
        row = {
            str(key).strip().lower(): (value.strip() if isinstance(value, str) else value)
            for key, value in raw.items()
            if key
        }
        if not any(str(value or "").strip() for value in row.values()):
            skipped += 1
            continue
        external_id = str(row.get("external_id") or "").strip()[:200]
        title = str(row.get("title") or "").strip()[:500]
        currency = str(row.get("currency") or "").strip().upper()[:8]
        if not external_id or not title or not currency:
            raise ValueError(f"Calendar row {line_number} needs external_id, title and currency.")
        try:
            scheduled_at = _when(row.get("scheduled_at"))
            actual = _number(row.get("actual"))
            forecast = _number(row.get("forecast"))
            previous = _number(row.get("previous"))
            revised_previous = _number(row.get("revised_previous"))
        except ValueError as exc:
            raise ValueError(f"Calendar row {line_number}: {exc}") from exc

        importance = str(row.get("importance") or "medium").strip().lower()
        if importance not in IMPORTANCE_LEVELS:
            importance = "medium"
        status = str(row.get("status") or "upcoming").strip().lower()
        if status not in EVENT_STATUSES:
            status = "upcoming"

        event = db.scalar(
            select(EconomicEvent).where(
                EconomicEvent.provider == provider,
                EconomicEvent.external_id == external_id,
            )
        )
        values = {
            "title": title,
            "currency": currency,
            "country": str(row.get("country") or "").strip()[:80],
            "category": str(row.get("category") or "").strip()[:40],
            "importance": importance,
            "scheduled_at": scheduled_at,
            "actual": actual,
            "forecast": forecast,
            "previous": previous,
            "revised_previous": revised_previous,
            "status": status,
            "source_url": str(row.get("source_url") or "").strip()[:1000],
        }
        if event is None:
            db.add(EconomicEvent(provider=provider, external_id=external_id, **values))
            created += 1
        else:
            changed = any(_different(getattr(event, key), value) for key, value in values.items())
            if changed:
                for key, value in values.items():
                    setattr(event, key, value)
                event.updated_at = datetime.now(UTC)
                updated += 1
            else:
                skipped += 1

    if created or updated:
        db.commit()
    return {
        "provider": provider,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total": created + updated + skipped,
    }


__all__ = ["import_calendar_csv"]
