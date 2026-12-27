"""Market Intelligence Engine services.

Phase 1 exposes the shared contracts and the source registry. Later phases add
collectors, classification, currency strength, anomalies and the aggregator.
"""

from .anomalies import detect_anomalies, robust_z
from .calendar import import_calendar_csv
from .classifier import Classification, classify_text
from .contracts import CalendarEvent, HealthResult, SourceItem
from .currency_impact import impact_score, surprise, surprise_sign
from .currency_strength import collect_strength, log_return, solve_strength
from .feeds import parse_feed
from .news import collect_due_sources, collect_source, news_dedupe_hash
from .refresh import refresh_enabled, refresh_once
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
    "Classification",
    "classify_text",
    "collect_due_sources",
    "collect_source",
    "collect_strength",
    "detect_anomalies",
    "impact_score",
    "import_calendar_csv",
    "log_return",
    "news_dedupe_hash",
    "parse_feed",
    "OFFICIAL_SOURCES",
    "SourceNotReviewedError",
    "due_sources",
    "get_source",
    "health_history",
    "list_sources",
    "record_health",
    "refresh_enabled",
    "refresh_once",
    "robust_z",
    "seed_sources",
    "seed_sources_if_enabled",
    "solve_strength",
    "surprise",
    "surprise_sign",
    "set_source_enabled",
    "source_status",
]
