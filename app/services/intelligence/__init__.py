"""Market Intelligence Engine services.

Phase 1 exposes the shared contracts and the source registry. Later phases add
collectors, classification, currency strength, anomalies and the aggregator.
"""

from .calendar import import_calendar_csv
from .contracts import CalendarEvent, HealthResult, SourceItem
from .feeds import parse_feed
from .news import collect_due_sources, collect_source, news_dedupe_hash
from .sources import (
    OFFICIAL_SOURCES,
    SourceNotReviewedError,
    due_sources,
    get_source,
    health_history,
    list_sources,
    record_health,
    seed_sources,
    seed_sources_if_enabled,
    set_source_enabled,
    source_status,
)

__all__ = [
    "CalendarEvent",
    "HealthResult",
    "SourceItem",
    "collect_due_sources",
    "collect_source",
    "import_calendar_csv",
    "news_dedupe_hash",
    "parse_feed",
    "OFFICIAL_SOURCES",
    "SourceNotReviewedError",
    "due_sources",
    "get_source",
    "health_history",
    "list_sources",
    "record_health",
    "seed_sources",
    "seed_sources_if_enabled",
    "set_source_enabled",
    "source_status",
]
