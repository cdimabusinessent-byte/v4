"""Market Intelligence Engine services.

Phase 1 exposes the shared contracts and the source registry. Later phases add
collectors, classification, currency strength, anomalies, event study and the
aggregator.
"""

from .aggregator import MarketIntelligenceAggregator
from .analysis import collect_analysis, save_anomalies, save_strength
from .anomalies import detect_anomalies, robust_z
from .calendar import import_calendar_csv
from .candle_cache import (
    CachedCandleReader,
    build_cached_reader,
    load_candles,
    refresh_candle_cache,
    store_candles,
)
from .classifier import Classification, classify_text
from .contracts import CalendarEvent, HealthResult, SourceItem
from .currency_impact import impact_score, surprise, surprise_sign
from .currency_strength import candle_rows, collect_strength, log_return, solve_strength
from .dashboard import (
    SUPPORTED_CURRENCIES,
    apply_snapshot_filters,
    build_instrument_context,
    read_dashboard_filters,
)
from .event_study import (
    REACTION_WINDOWS,
    compute_reactions,
    overlapping_event_times,
    run_event_study,
    save_reactions,
)
from .feeds import parse_feed
from .news import build_user_agent, collect_due_sources, collect_source, news_dedupe_hash
from .notifications import notify_high_impact_events
from .refresh import candle_cache_enabled, refresh_enabled, refresh_once
from .retention import purge_intelligence_data
from .signal_context import VALID_MODES, build_signal_context, resolve_intelligence_mode
from .sources import (
    OFFICIAL_SOURCES,
    SUPPORTED_COLLECTOR_KINDS,
    SourceNotReviewedError,
    SourcePermissionRequiredError,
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
    "MarketIntelligenceAggregator",
    "CalendarEvent",
    "HealthResult",
    "SourceItem",
    "Classification",
    "REACTION_WINDOWS",
    "SUPPORTED_CURRENCIES",
    "apply_snapshot_filters",
    "build_instrument_context",
    "read_dashboard_filters",
    "CachedCandleReader",
    "build_cached_reader",
    "candle_cache_enabled",
    "candle_rows",
    "classify_text",
    "collect_analysis",
    "collect_due_sources",
    "collect_source",
    "collect_strength",
    "compute_reactions",
    "detect_anomalies",
    "impact_score",
    "import_calendar_csv",
    "load_candles",
    "log_return",
    "build_user_agent",
    "news_dedupe_hash",
    "notify_high_impact_events",
    "overlapping_event_times",
    "parse_feed",
    "purge_intelligence_data",
    "OFFICIAL_SOURCES",
    "SUPPORTED_COLLECTOR_KINDS",
    "SourceNotReviewedError",
    "SourcePermissionRequiredError",
    "due_sources",
    "get_source",
    "health_history",
    "list_sources",
    "record_health",
    "refresh_candle_cache",
    "refresh_enabled",
    "refresh_once",
    "robust_z",
    "run_event_study",
    "save_anomalies",
    "save_reactions",
    "save_strength",
    "seed_sources",
    "seed_sources_if_enabled",
    "solve_strength",
    "store_candles",
    "surprise",
    "surprise_sign",
    "set_source_enabled",
    "source_status",
    "VALID_MODES",
    "build_signal_context",
    "resolve_intelligence_mode",
]
