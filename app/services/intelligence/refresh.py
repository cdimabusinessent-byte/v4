"""One intelligence refresh pass.

The scheduled loop and the admin endpoint call the same function, so a manual
run does exactly what the schedule does. The pass collects every due source and
returns counts. It never raises a provider error to the caller.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from .news import Fetcher, collect_due_sources
from .sources import due_sources


def refresh_enabled(settings: Any) -> bool:
    """The engine and its loop run only when intelligence is enabled."""
    return bool(getattr(settings, "intelligence_enabled", False))


async def refresh_once(
    db: Session,
    settings: Any,
    *,
    fetcher: Fetcher | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run one pass over due sources and return a JSON-safe summary."""
    stamp = now or datetime.now(UTC)
    if not refresh_enabled(settings):
        return {
            "enabled": False,
            "as_of": stamp.isoformat(),
            "sources": [],
            "due": 0,
            "stored": 0,
            "skipped_items": 0,
            "failed": 0,
            "skipped": True,
            "reason": "intelligence_disabled",
        }

    due = len(due_sources(db, stamp))
    results = await collect_due_sources(db, fetcher=fetcher, settings=settings, now=stamp)
    stored = sum(int(item.get("stored") or 0) for item in results)
    skipped_items = sum(int(item.get("skipped") or 0) for item in results)
    failed = sum(1 for item in results if not item.get("ok"))
    return {
        "enabled": True,
        "as_of": stamp.isoformat(),
        "sources": results,
        "due": due,
        "stored": stored,
        "skipped_items": skipped_items,
        "failed": failed,
        "skipped": False,
        "reason": None,
    }


__all__ = ["refresh_enabled", "refresh_once"]
