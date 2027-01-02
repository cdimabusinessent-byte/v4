"""Market Intelligence Engine core tables (docs/MARKET_INTELLIGENCE_ENGINE_PLAN.md).

Phase 1 adds the source registry, source health and one tenant-owned table
for per-user preferences. The public market data tables arrive in later phases.

The source and health tables are global: they hold public provider metadata,
not tenant data. They stay outside ``RLS_TENANT_TABLES``, like ``macro_snapshots``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class IntelligenceSource(Base):
    """One external news, calendar or data source.

    A source is disabled until an operator records the licence review date.
    ``terms_reviewed_at`` is the hard gate; the collector refuses an enabled
    source with no review.
    """

    __tablename__ = "intelligence_sources"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(20), default="rss", index=True)
    url: Mapped[str] = mapped_column(String(500))
    enabled: Mapped[bool] = mapped_column(default=False, index=True)
    poll_seconds: Mapped[int] = mapped_column(Integer, default=900)
    terms_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    automated_access_permission_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terms_note: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class IntelligenceSourceHealth(Base):
    """One append-only health record for one source poll."""

    __tablename__ = "intelligence_source_health"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("intelligence_sources.id"), index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    ok: Mapped[bool] = mapped_column(default=False, index=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    items: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketNews(Base):
    """One stored news or announcement item.

    Global table. ``dedupe_hash`` is unique per source, so a repeated feed item
    is skipped. The full article is never stored; only metadata and a short
    summary are kept.
    """

    __tablename__ = "market_news"
    __table_args__ = (
        UniqueConstraint("source_id", "dedupe_hash", name="uq_market_news_source_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("intelligence_sources.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(String(1000), default="")
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    currencies_json: Mapped[str] = mapped_column(Text, default="[]")
    category: Mapped[str] = mapped_column(String(40), default="", index=True)
    sentiment: Mapped[str] = mapped_column(String(20), default="neutral")
    importance: Mapped[str] = mapped_column(String(20), default="medium", index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    facts_json: Mapped[str] = mapped_column(Text, default="{}")
    dedupe_hash: Mapped[str] = mapped_column(String(64), index=True)


class EconomicEvent(Base):
    """One economic calendar event.

    Global table. ``(provider, external_id)`` is the dedupe key.
    """

    __tablename__ = "economic_events"
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_economic_events_provider_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    provider: Mapped[str] = mapped_column(String(40), default="manual", index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500))
    currency: Mapped[str] = mapped_column(String(8), default="", index=True)
    country: Mapped[str] = mapped_column(String(80), default="")
    category: Mapped[str] = mapped_column(String(40), default="", index=True)
    importance: Mapped[str] = mapped_column(String(20), default="medium", index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actual: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast: Mapped[float | None] = mapped_column(Float, nullable=True)
    previous: Mapped[float | None] = mapped_column(Float, nullable=True)
    revised_previous: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="upcoming", index=True)
    source_url: Mapped[str] = mapped_column(String(1000), default="")
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class IntelligenceUserPreference(Base):
    """Per-user saved view and notice settings.

    This is the only tenant-owned table in Phase 1, so it is the only one in
    ``RLS_TENANT_TABLES``. The public intelligence tables stay global.
    """

    __tablename__ = "intelligence_user_preferences"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_intelligence_user_preferences_tenant_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True, index=True)
    watchlist_json: Mapped[str] = mapped_column(Text, default="[]")
    notify_events: Mapped[bool] = mapped_column(default=True)
    notify_anomalies: Mapped[bool] = mapped_column(default=True)
    min_importance: Mapped[str] = mapped_column(String(20), default="high")
    reminder_lead_minutes: Mapped[int] = mapped_column(Integer, default=60)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class CurrencyStrengthSnapshot(Base):
    """One stored currency strength result per refresh and timeframe.

    Global table. The page and the AI read the newest row; nothing here is
    tenant data.
    """

    __tablename__ = "currency_strength_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    timeframe: Mapped[str] = mapped_column(String(8), default="H1", index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class MarketAnomaly(Base):
    """One detected market anomaly.

    Global table. Append-only. A row is deduplicated by
    ``(symbol, timeframe, kind, bucket)`` so a cooldown stops alert floods.
    Every row has an ``expires_at``.
    """

    __tablename__ = "market_anomalies"
    __table_args__ = (
        UniqueConstraint("symbol", "timeframe", "kind", "bucket", name="uq_market_anomalies_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    symbol: Mapped[str] = mapped_column(String(40), index=True)
    timeframe: Mapped[str] = mapped_column(String(8), default="H1", index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(20), default="low", index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    measurements_json: Mapped[str] = mapped_column(Text, default="{}")
    bucket: Mapped[str] = mapped_column(String(40), default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketCandleCache(Base):
    """Newest candle series per symbol and interval.

    Global table. The MT5 worker writes it and the web process reads it, so
    the intelligence analysis needs no broker session of its own. One row per
    ``(symbol, interval)``. ``as_of`` is the write time and decides freshness.
    """

    __tablename__ = "market_candle_cache"
    __table_args__ = (
        UniqueConstraint("symbol", "interval", name="uq_market_candle_cache_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    symbol: Mapped[str] = mapped_column(String(40), index=True)
    interval: Mapped[str] = mapped_column(String(8), index=True)
    provider: Mapped[str] = mapped_column(String(20), default="")
    bars: Mapped[int] = mapped_column(Integer, default=0)
    payload_json: Mapped[str] = mapped_column(Text, default="[]")
    first_candle_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_candle_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class HistoricalEventReaction(Base):
    """One measured price reaction to one economic event.

    Global table. Unique by ``(event_id, symbol, window_minutes)`` so a rerun
    updates a row instead of adding a duplicate. ``overlapping`` flags a
    reaction that shares its window with another event. ``as_of`` records the
    run time, so a result can be reproduced.
    """

    __tablename__ = "historical_event_reactions"
    __table_args__ = (
        UniqueConstraint("event_id", "symbol", "window_minutes", name="uq_historical_event_reactions_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("economic_events.id"), index=True)
    symbol: Mapped[str] = mapped_column(String(40), index=True)
    window_minutes: Mapped[int] = mapped_column(Integer, index=True)
    price_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae: Mapped[float | None] = mapped_column(Float, nullable=True)
    volatility_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    volatility_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    overlapping: Mapped[bool] = mapped_column(default=False, index=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


__all__ = [
    "CurrencyStrengthSnapshot",
    "EconomicEvent",
    "HistoricalEventReaction",
    "MarketCandleCache",
    "IntelligenceSource",
    "IntelligenceSourceHealth",
    "IntelligenceUserPreference",
    "MarketAnomaly",
    "MarketNews",
]
