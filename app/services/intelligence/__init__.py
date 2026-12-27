"""Market Intelligence Engine services.

Phase 1 exposes the shared contracts and the source registry. Later phases add
collectors, classification, currency strength, anomalies and the aggregator.
"""

from .contracts import CalendarEvent, HealthResult, SourceItem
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
