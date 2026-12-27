"""Phase 1 tests for the Market Intelligence Engine.

Covers: settings defaults, the source registry, the licence gate, due-source
logic, health writes, contracts, RLS handling and migration 000054.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.config import Settings
from app.models import Base
from app.models.intelligence import IntelligenceSource, IntelligenceSourceHealth, IntelligenceUserPreference
from app.services.intelligence import (
    CalendarEvent,
    HealthResult,
    OFFICIAL_SOURCES,
    SourceItem,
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
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def test_settings_defaults_are_safe() -> None:
    settings = Settings()
    assert settings.intelligence_enabled is False
    assert settings.intelligence_ai_enabled is False
    assert settings.intelligence_refresh_seconds == 300
    assert settings.intelligence_source_timeout_seconds == 15.0
    assert settings.intelligence_event_window_minutes_before == 60
    assert settings.intelligence_calendar_provider == "manual"


def test_seed_sources_is_idempotent_and_starts_disabled() -> None:
    db = make_db()
    added = seed_sources(db)
    assert added == len(OFFICIAL_SOURCES)
    assert seed_sources(db) == 0

    sources = list_sources(db)
    assert len(sources) == len(OFFICIAL_SOURCES)
    assert {source.code for source in sources} >= {
        "federal_reserve",
        "ecb",
        "bank_of_england",
        "bank_of_japan",
        "bank_of_canada",
        "rba",
        "snb",
        "rbnz",
    }
    assert all(source.enabled is False for source in sources)
    assert all(source.terms_reviewed_at is None for source in sources)
    db.close()


def test_enabling_a_source_needs_a_terms_review() -> None:
    db = make_db()
    seed_sources(db)
    with pytest.raises(SourceNotReviewedError):
        set_source_enabled(db, "ecb", True)

    reviewed = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    source = set_source_enabled(
        db,
        "ecb",
        True,
        reviewed_at=reviewed,
        terms_note="Public press RSS; metadata only.",
        poll_seconds=600,
    )
    assert source.enabled is True
    assert source.terms_reviewed_at.replace(tzinfo=UTC) == reviewed
    assert source.poll_seconds == 600
    assert source.terms_note.startswith("Public press RSS")
    db.close()


def test_due_sources_respect_the_poll_interval() -> None:
    db = make_db()
    seed_sources(db)
    reviewed = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    set_source_enabled(db, "federal_reserve", True, reviewed_at=reviewed, poll_seconds=300)
    source = get_source(db, "federal_reserve")
    assert source is not None

    now = datetime(2026, 12, 27, 12, 5, tzinfo=UTC)
    assert [item.code for item in due_sources(db, now)] == ["federal_reserve"]

    record_health(db, source, ok=True, items=3, now=now)
    assert due_sources(db, now) == []
    assert [item.code for item in due_sources(db, now + timedelta(seconds=299))] == []
    assert [item.code for item in due_sources(db, now + timedelta(seconds=300))] == ["federal_reserve"]
    db.close()


def test_due_sources_honor_backoff_after_a_failed_poll() -> None:
    db = make_db()
    seed_sources(db)
    reviewed = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    set_source_enabled(db, "ecb", True, reviewed_at=reviewed, poll_seconds=300)
    source = get_source(db, "ecb")
    assert source is not None

    failed_at = datetime(2026, 12, 27, 12, 5, tzinfo=UTC)
    record_health(db, source, ok=False, error_code="provider_unavailable", now=failed_at)

    # The poll interval has passed, but the failure backoff still blocks a retry.
    assert due_sources(db, failed_at + timedelta(seconds=300)) == []
    assert due_sources(db, failed_at + timedelta(seconds=599)) == []
    assert [item.code for item in due_sources(db, failed_at + timedelta(seconds=600))] == ["ecb"]
    db.close()


def test_seed_sources_runs_only_when_intelligence_is_enabled() -> None:
    db = make_db()
    assert seed_sources_if_enabled(db, Settings(intelligence_enabled=False)) == 0
    assert list_sources(db) == []

    assert seed_sources_if_enabled(db, Settings(intelligence_enabled=True)) == len(OFFICIAL_SOURCES)
    assert len(list_sources(db)) == len(OFFICIAL_SOURCES)
    db.close()


def test_health_history_records_failures_and_success() -> None:
    db = make_db()
    seed_sources(db)
    reviewed = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    set_source_enabled(db, "ecb", True, reviewed_at=reviewed)
    source = get_source(db, "ecb")
    assert source is not None

    failed_at = datetime(2026, 12, 27, 12, 1, tzinfo=UTC)
    health = record_health(
        db,
        source,
        ok=False,
        http_status=503,
        error_code="provider_unavailable",
        now=failed_at,
    )
    assert health.ok is False
    assert health.error_code == "provider_unavailable"
    assert health.next_attempt_at is not None
    assert source.last_success_at is None

    ok_at = datetime(2026, 12, 27, 12, 2, tzinfo=UTC)
    health = record_health(db, source, ok=True, items=4, now=ok_at)
    assert health.ok is True
    assert health.items == 4
    assert source.last_success_at is not None

    history = health_history(db, source.id)
    assert len(history) == 2
    assert history[0].ok is True
    status = source_status(db)
    ecb = next(item for item in status if item["code"] == "ecb")
    assert ecb["latest_ok"] is True
    assert ecb["last_success_at"] is not None
    db.close()


def test_contracts_normalise_timestamps_to_utc() -> None:
    item = SourceItem(
        source_code="ecb",
        external_id="1",
        title="Rate decision",
        url="https://example.com/1",
        published_at=datetime(2026, 12, 27, 12, 0),
    )
    assert item.published_at.tzinfo is not None
    event = CalendarEvent(
        provider="manual",
        external_id="2",
        title="CPI",
        currency="USD",
        scheduled_at=datetime(2026, 12, 27, 13, 30),
        importance="unknown",
        status="unknown",
    )
    assert event.importance == "medium"
    assert event.status == "upcoming"
    assert event.scheduled_at.tzinfo is not None
    assert HealthResult(ok=True, items=1).ok is True


def test_public_tables_stay_outside_rls_and_preferences_are_inside() -> None:
    for table in (
        "intelligence_sources",
        "intelligence_source_health",
        "intelligence_user_preferences",
    ):
        assert Base.metadata.tables.get(table) is not None
    assert "intelligence_user_preferences" in RLS_TENANT_TABLES
    assert "intelligence_sources" not in RLS_TENANT_TABLES
    assert "intelligence_source_health" not in RLS_TENANT_TABLES


def test_migration_000054_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_market_intelligence.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000054_market_intelligence_core")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {
        "intelligence_sources",
        "intelligence_source_health",
        "intelligence_user_preferences",
    } <= tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000054_market_intelligence_core"

    command.downgrade(config, "20261227_000053_ai_companion_voice")
    tables = set(inspect(engine).get_table_names())
    assert "intelligence_sources" not in tables
    assert "intelligence_source_health" not in tables
    assert "intelligence_user_preferences" not in tables
    engine.dispose()
