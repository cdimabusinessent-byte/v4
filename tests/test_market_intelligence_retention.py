"""Retention tests for the Market Intelligence Engine.

Covers the date cutoffs for news, anomalies and source health, the plan
defaults, the configurable days, and the scheduled maintenance pass that runs
retention even when billing is off.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base
from app.models.intelligence import (
    IntelligenceSource,
    IntelligenceSourceHealth,
    MarketAnomaly,
    MarketNews,
)
from app.services.bot_runtime import (
    intelligence_retention_enabled,
    run_billing_maintenance_once,
)
from app.services.intelligence.retention import (
    DEFAULT_ANOMALY_RETENTION_DAYS,
    DEFAULT_NEWS_RETENTION_DAYS,
    DEFAULT_SOURCE_HEALTH_RETENTION_DAYS,
    purge_intelligence_data,
)

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def settings_for(**overrides: object) -> SimpleNamespace:
    values = {"billing_enabled": False, "intelligence_enabled": True}
    values.update(overrides)
    return SimpleNamespace(**values)


def add_source(db: Session) -> IntelligenceSource:
    source = IntelligenceSource(
        code="ecb",
        name="European Central Bank",
        kind="rss",
        url="https://www.ecb.europa.eu/rss/press.html",
        enabled=True,
        terms_reviewed_at=NOW - timedelta(days=30),
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def add_news(db: Session, source_id: int, collected_at: datetime) -> MarketNews:
    item = MarketNews(
        source_id=source_id,
        external_id=f"news-{collected_at.timestamp()}",
        url=f"https://example.test/{int(collected_at.timestamp())}",
        title="Monetary policy decisions",
        summary="ECB keeps rates unchanged.",
        published_at=collected_at,
        collected_at=collected_at,
        dedupe_hash=f"{int(collected_at.timestamp()):064x}"[-64:],
    )
    db.add(item)
    db.commit()
    return item


def add_anomaly(db: Session, detected_at: datetime) -> MarketAnomaly:
    item = MarketAnomaly(
        detected_at=detected_at,
        symbol="EURUSD",
        timeframe="H1",
        kind="volatility",
        severity="high",
        confidence=0.7,
        measurements_json="{}",
        bucket=detected_at.strftime("%Y%m%dT%H%M"),
        expires_at=detected_at + timedelta(minutes=60),
    )
    db.add(item)
    db.commit()
    return item


def add_health(db: Session, source_id: int, checked_at: datetime) -> IntelligenceSourceHealth:
    item = IntelligenceSourceHealth(
        source_id=source_id,
        checked_at=checked_at,
        ok=True,
        items=3,
        next_attempt_at=checked_at + timedelta(minutes=15),
    )
    db.add(item)
    db.commit()
    return item


def count(db: Session, model: object) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def test_purge_uses_the_plan_defaults() -> None:
    db, _ = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=DEFAULT_NEWS_RETENTION_DAYS + 1))
    add_news(db, source.id, NOW - timedelta(days=10))
    add_anomaly(db, NOW - timedelta(days=DEFAULT_ANOMALY_RETENTION_DAYS + 1))
    add_anomaly(db, NOW - timedelta(days=10))
    add_health(db, source.id, NOW - timedelta(days=DEFAULT_SOURCE_HEALTH_RETENTION_DAYS + 1))
    add_health(db, source.id, NOW - timedelta(days=5))

    result = purge_intelligence_data(db, settings_for(), now=NOW)
    assert result == {"news_purged": 1, "anomalies_purged": 1, "source_health_purged": 1}
    assert count(db, MarketNews) == 1
    assert count(db, MarketAnomaly) == 1
    assert count(db, IntelligenceSourceHealth) == 1
    # The source registry itself is never purged.
    assert count(db, IntelligenceSource) == 1

    # A second pass finds nothing to delete.
    assert purge_intelligence_data(db, settings_for(), now=NOW) == {
        "news_purged": 0,
        "anomalies_purged": 0,
        "source_health_purged": 0,
    }
    db.close()


def test_purge_keeps_a_row_exactly_at_the_cutoff() -> None:
    db, _ = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=DEFAULT_NEWS_RETENTION_DAYS))
    add_anomaly(db, NOW - timedelta(days=DEFAULT_ANOMALY_RETENTION_DAYS))
    add_health(db, source.id, NOW - timedelta(days=DEFAULT_SOURCE_HEALTH_RETENTION_DAYS))

    result = purge_intelligence_data(db, settings_for(), now=NOW)
    assert result == {"news_purged": 0, "anomalies_purged": 0, "source_health_purged": 0}
    assert count(db, MarketNews) == 1
    assert count(db, MarketAnomaly) == 1
    assert count(db, IntelligenceSourceHealth) == 1
    db.close()


def test_purge_honors_the_configured_days() -> None:
    db, _ = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=2))
    add_anomaly(db, NOW - timedelta(days=2))
    add_health(db, source.id, NOW - timedelta(days=2))

    settings = settings_for(
        intelligence_news_retention_days=1,
        intelligence_anomaly_retention_days=90,
        intelligence_source_health_retention_days=1,
    )
    result = purge_intelligence_data(db, settings, now=NOW)
    assert result == {"news_purged": 1, "anomalies_purged": 0, "source_health_purged": 1}
    assert count(db, MarketNews) == 0
    assert count(db, MarketAnomaly) == 1
    assert count(db, IntelligenceSourceHealth) == 0
    db.close()


def test_a_bad_retention_value_falls_back_to_the_default() -> None:
    db, _ = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=2))
    settings = settings_for(intelligence_news_retention_days="not a number")
    result = purge_intelligence_data(db, settings, now=NOW)
    assert result["news_purged"] == 0
    assert count(db, MarketNews) == 1
    db.close()


def test_maintenance_pass_runs_retention_when_billing_is_off() -> None:
    db, factory = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=91))
    add_news(db, source.id, NOW - timedelta(days=10))
    add_health(db, source.id, NOW - timedelta(days=40))

    settings = settings_for(billing_enabled=False, intelligence_enabled=True)
    assert intelligence_retention_enabled(settings) is True

    result = asyncio.run(run_billing_maintenance_once(settings, factory))
    assert result["skipped"] == 0
    assert result["news_purged"] == 1
    assert result["source_health_purged"] == 1
    assert "trials_ended" not in result
    db.expire_all()
    assert count(db, MarketNews) == 1
    assert count(db, IntelligenceSourceHealth) == 0
    db.close()


def test_maintenance_pass_does_nothing_when_both_jobs_are_off() -> None:
    db, factory = make_db()
    source = add_source(db)
    add_news(db, source.id, NOW - timedelta(days=400))

    settings = settings_for(billing_enabled=False, intelligence_enabled=False)
    assert intelligence_retention_enabled(settings) is False

    result = asyncio.run(run_billing_maintenance_once(settings, factory))
    assert result["skipped"] == 1
    db.expire_all()
    assert count(db, MarketNews) == 1
    db.close()
