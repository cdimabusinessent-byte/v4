"""One intelligence refresh pass.

The scheduled loop and the admin endpoint call the same function, so a manual
run does exactly what the schedule does. The pass collects every due source,
then saves one currency strength snapshot and its anomalies when a candle
reader is supplied. It returns counts. It never raises a provider error to the
caller.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from .analysis import analysis_block_reason, collect_analysis
from .currency_strength import CandleReader
from .news import Fetcher, collect_due_sources
from .sources import due_sources


def refresh_enabled(settings: Any) -> bool:
    """The engine and its loop run only when intelligence is enabled."""
    return bool(getattr(settings, "intelligence_enabled", False))


def _empty_analysis(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "reason": reason,
        "timeframe": "H1",
        "pairs": 0,
        "pairs_read": 0,
        "failed_pairs": [],
        "timed_out_pairs": [],
        "skipped_pairs": [],
        "budget_exceeded": False,
        "stopped_early": False,
        "strength_saved": False,
        "anomalies_found": 0,
        "anomalies_saved": 0,
    }


async def refresh_once(
    db: Session,
    settings: Any,
    *,
    fetcher: Fetcher | None = None,
    read_candles: CandleReader | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run one pass and return a JSON-safe summary.

    The analysis block says what the pass did with market data: saved a
    strength snapshot, saved anomalies, or why it could not.
    """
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
            "analysis": _empty_analysis("intelligence_disabled"),
            "skipped": True,
            "reason": "intelligence_disabled",
        }

    due = len(due_sources(db, stamp))
    results = await collect_due_sources(db, fetcher=fetcher, settings=settings, now=stamp)
    stored = sum(int(item.get("stored") or 0) for item in results)
    skipped_items = sum(int(item.get("skipped") or 0) for item in results)
    failed = sum(1 for item in results if not item.get("ok"))

    blocked = analysis_block_reason(settings)
    if blocked is not None:
        analysis = _empty_analysis(blocked)
    elif read_candles is None:
        analysis = _empty_analysis("no_candle_reader")
    else:
        try:
            analysis = await collect_analysis(db, read_candles, settings=settings, now=stamp)
        except Exception as exc:  # noqa: BLE001 - the loop must keep running
            analysis = _empty_analysis("analysis_failed")
            analysis["error"] = str(exc)

    return {
        "enabled": True,
        "as_of": stamp.isoformat(),
        "sources": results,
        "due": due,
        "stored": stored,
        "skipped_items": skipped_items,
        "failed": failed,
        "analysis": analysis,
        "skipped": False,
        "reason": None,
    }


__all__ = ["refresh_enabled", "refresh_once"]
