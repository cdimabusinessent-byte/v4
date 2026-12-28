"""Phase 7 validation tests for the Market Intelligence Engine.

Covers the validation gate: disabled-by-default signal context, provider
outage handling, context-only intelligence, high-impact notice opt-in and
throttle, and the strategy intelligence-mode migration.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, Tenant
from app.models.intelligence import IntelligenceUserPreference, MarketNews
from app.services.intelligence import (
    MarketIntelligenceAggregator,
    build_signal_context,
    collect_source,
    get_source,
    health_history,
    notify_high_impact_events,
    resolve_intelligence_mode,
    seed_sources,
    set_source_enabled,
)
from app.models.intelligence import EconomicEvent

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def test_disabled_intelligence_adds_no_signal_context() -> None:
    settings = SimpleNamespace(intelligence_enabled=False)
    strategy_config = SimpleNamespace(intelligence_mode="confirmation")
    assert resolve_intelligence_mode(settings, strategy_config) is None
    assert build_signal_context(None, settings) is None


def test_provider_outage_returns_no_signal_context(monkeypatch) -> None:
    def boom(cls: object, db: object, *, now: datetime | None = None) -> dict[str, object]:
        raise RuntimeError("provider down")

    monkeypatch.setattr(MarketIntelligenceAggregator, "build", classmethod(boom))
    settings = SimpleNamespace(intelligence_enabled=True, intelligence_mode="informational")
    assert build_signal_context(object(), settings) is None


def test_collector_provider_outage_writes_failure_health() -> None:
    db = make_db()
    seed_sources(db)
    set_source_enabled(db, "ecb", True, reviewed_at=datetime(2026, 12, 27, 12, 0, tzinfo=UTC))
    source = get_source(db, "ecb")
    assert source is not None

    async def fetch_failed(url: str, headers: dict[str, str]) -> tuple[int, str]:
        raise RuntimeError("network down")

    result = asyncio.run(collect_source(db, source, fetcher=fetch_failed))
    assert result["ok"] is False
    assert result["error"] == "fetch_failed"
    history = health_history(db, source.id)
    assert len(history) == 1
    assert history[0].ok is False
    assert history[0].error_code == "fetch_failed"
    assert db.scalar(select(MarketNews.id)) is None
    db.close()


def test_intelligence_context_is_context_only(monkeypatch) -> None:
    snapshot = {
        "as_of": "2026-12-28T09:00:00+00:00",
        "stale": False,
        "regime": "unknown",
        "overall_confidence": 0.7,
        "currencies": {
            "available": True,
            "currencies": {
                "EUR": {"rank": 1, "score": 0.8},
                "USD": {"rank": 2, "score": 0.7},
            },
            "conflicting": ["USDJPY"],
        },
        "events": {"upcoming": []},
        "anomalies": {"items": []},
        "risk_conditions": {"available": True, "stale": False},
    }
    monkeypatch.setattr(
        MarketIntelligenceAggregator,
        "build",
        classmethod(lambda cls, db, *, now=None: snapshot),
    )
    settings = SimpleNamespace(intelligence_enabled=True, intelligence_mode="informational")
    context = build_signal_context(object(), settings)
    assert context is not None
    assert context["mode"] == "informational"
    assert context["currencies"]["EUR"]["rank"] == 1
    assert context["currencies"]["USD"]["rank"] == 2
    assert "action" not in context
    assert "order" not in context
    assert "suggested_action" not in context


def test_high_impact_notices_are_opt_in_and_throttled() -> None:
    db = make_db()
    now = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
    db.add_all(
        [
            Tenant(id="tenant-events", name="Events tenant"),
            Tenant(id="tenant-quiet", name="Quiet tenant"),
            IntelligenceUserPreference(
                tenant_id="tenant-events",
                notify_events=True,
                min_importance="high",
            ),
            IntelligenceUserPreference(
                tenant_id="tenant-quiet",
                notify_events=False,
                min_importance="high",
            ),
            EconomicEvent(
                provider="manual",
                external_id="phase7-cpi",
                title="US CPI",
                currency="USD",
                importance="high",
                scheduled_at=now + timedelta(hours=1),
            ),
        ]
    )
    db.commit()
    settings = SimpleNamespace(intelligence_notification_throttle_minutes=60)
    assert notify_high_impact_events(db, settings, now=now) == 1
    assert notify_high_impact_events(db, settings, now=now + timedelta(minutes=5)) == 0
    assert notify_high_impact_events(db, settings, now=now + timedelta(minutes=61)) == 1
    db.close()


def test_migration_000060_upgrades_and_downgrades_strategy_intelligence_mode(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_intelligence_mode.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000059_global_rls_cleanup")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    columns = {column["name"] for column in inspect(engine).get_columns("strategy_configs")}
    assert "intelligence_mode" not in columns

    command.upgrade(config, "20261227_000060_strategy_intelligence_mode")
    columns = {column["name"] for column in inspect(engine).get_columns("strategy_configs")}
    assert "intelligence_mode" in columns
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000060_strategy_intelligence_mode"

    command.downgrade(config, "20261227_000059_global_rls_cleanup")
    columns = {column["name"] for column in inspect(engine).get_columns("strategy_configs")}
    assert "intelligence_mode" not in columns
    engine.dispose()
