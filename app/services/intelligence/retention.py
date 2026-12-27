"""Data retention for the Market Intelligence Engine.

The maintenance pass calls ``purge_intelligence_data``. It deletes old rows
from three global tables and returns the counts:

* ``market_news``: rows collected more than ``intelligence_news_retention_days``
  ago (default 90). News is kept from its collection time, so an old article
  collected today stays for the full period.
* ``market_anomalies``: rows detected more than
  ``intelligence_anomaly_retention_days`` ago (default 90).
* ``intelligence_source_health``: rows checked more than
  ``intelligence_source_health_retention_days`` ago (default 30).

Event reactions are kept. A row exactly at the cutoff is kept; only rows
older than the cutoff are deleted.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.intelligence import (
    IntelligenceSourceHealth,
    MarketAnomaly,
    MarketNews,
)

DEFAULT_NEWS_RETENTION_DAYS = 90
DEFAULT_ANOMALY_RETENTION_DAYS = 90
DEFAULT_SOURCE_HEALTH_RETENTION_DAYS = 30


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _days(settings: Any, name: str, default: int) -> int:
    value = getattr(settings, name, default)
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = default
    # A retention of zero or less would delete rows still in use.
    return max(1, days)


def purge_intelligence_data(
    db: Session,
    settings: Any,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    """Delete rows past their retention period. Return the counts removed.

    Safe to run twice: a second pass finds nothing to delete. Missing settings
    use the plan defaults: news 90 days, anomalies 90 days, source health
    30 days.
    """
    stamp = _aware(now)
    news_cutoff = stamp - timedelta(days=_days(settings, "intelligence_news_retention_days", DEFAULT_NEWS_RETENTION_DAYS))
    anomaly_cutoff = stamp - timedelta(
        days=_days(settings, "intelligence_anomaly_retention_days", DEFAULT_ANOMALY_RETENTION_DAYS)
    )
    health_cutoff = stamp - timedelta(
        days=_days(settings, "intelligence_source_health_retention_days", DEFAULT_SOURCE_HEALTH_RETENTION_DAYS)
    )

    news = db.execute(
        delete(MarketNews)
        .where(MarketNews.collected_at < news_cutoff)
        .execution_options(synchronize_session=False)
    )
    anomalies = db.execute(
        delete(MarketAnomaly)
        .where(MarketAnomaly.detected_at < anomaly_cutoff)
        .execution_options(synchronize_session=False)
    )
    health = db.execute(
        delete(IntelligenceSourceHealth)
        .where(IntelligenceSourceHealth.checked_at < health_cutoff)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    return {
        "news_purged": int(news.rowcount or 0),
        "anomalies_purged": int(anomalies.rowcount or 0),
        "source_health_purged": int(health.rowcount or 0),
    }


__all__ = [
    "DEFAULT_ANOMALY_RETENTION_DAYS",
    "DEFAULT_NEWS_RETENTION_DAYS",
    "DEFAULT_SOURCE_HEALTH_RETENTION_DAYS",
    "purge_intelligence_data",
]
