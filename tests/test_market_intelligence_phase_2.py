"""Phase 2 tests for the Market Intelligence Engine.

Covers RSS/Atom parsing, dedupe, feed collection, health writes, the manual
calendar import and migration 000055.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.models import Base
from app.models.intelligence import EconomicEvent, IntelligenceSourceHealth, MarketNews
from app.services.intelligence import (
    collect_source,
    import_calendar_csv,
    news_dedupe_hash,
    parse_feed,
    seed_sources,
    set_source_enabled,
)
from app.services.intelligence.sources import get_source, health_history
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Fed</title>
<item>
  <title>Federal Reserve issues FOMC statement</title>
  <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261227a.htm</link>
  <guid>monetary20261227a</guid>
  <pubDate>Wed, 27 Dec 2026 12:00:00 GMT</pubDate>
  <description><![CDATA[<p>The Committee decided to maintain the target range.</p>]]></description>
</item>
<item>
  <title>Speech by Governor on inflation</title>
  <link>https://www.federalreserve.gov/newsevents/speech/20261227a.htm</link>
  <guid>speech20261227a</guid>
  <pubDate>Wed, 27 Dec 2026 14:30:00 +0000</pubDate>
  <description>Inflation remains the focus.</description>
</item>
</channel></rss>
"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>ECB press</title>
  <entry>
    <title>Monetary policy decisions</title>
    <link rel="alternate" href="https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261227.en.html"/>
    <id>tag:ecb.europa.eu,2026:mp261227</id>
    <updated>2026-12-27T13:15:00Z</updated>
    <summary>ECB keeps rates unchanged.</summary>
  </entry>
</feed>
"""


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def enabled_source(db: Session, code: str = "ecb") -> object:
    seed_sources(db)
    set_source_enabled(db, code, True, reviewed_at=datetime(2026, 12, 27, 12, 0, tzinfo=UTC))
    source = get_source(db, code)
    assert source is not None
    return source


def test_parse_rss_and_atom_to_utc() -> None:
    rss = parse_feed(RSS, "federal_reserve")
    assert len(rss) == 2
    assert rss[0].title.startswith("Federal Reserve")
    assert rss[0].url.endswith("monetary20261227a.htm")
    assert rss[0].published_at.tzinfo is not None
    assert rss[0].published_at.astimezone(UTC).hour == 12
    assert "The Committee decided" in rss[0].summary
    assert "<p>" not in rss[0].summary

    atom = parse_feed(ATOM, "ecb")
    assert len(atom) == 1
    assert atom[0].url.endswith("ecb.mp261227.en.html")
    assert atom[0].external_id.startswith("tag:ecb.europa.eu")
    assert atom[0].published_at.astimezone(UTC).hour == 13


def test_parse_invalid_feed_raises_value_error() -> None:
    with pytest.raises(ValueError):
        parse_feed("<not xml", "ecb")


def test_dedupe_hash_is_stable_and_source_specific() -> None:
    item = parse_feed(RSS, "federal_reserve")[0]
    other = parse_feed(RSS, "ecb")[0]
    assert news_dedupe_hash(item) == news_dedupe_hash(item)
    assert news_dedupe_hash(item) != news_dedupe_hash(other)


def test_collector_stores_new_items_and_skips_repeats_on_second_run() -> None:
    db = make_db()
    source = enabled_source(db)

    async def fetcher(url: str, headers: dict[str, str]) -> tuple[int, str]:
        assert "BeaconMarketIntelligence" in headers["User-Agent"]
        return 200, ATOM

    first = asyncio.run(collect_source(db, source, fetcher=fetcher))
    assert first == {"source": "ecb", "ok": True, "fetched": 1, "stored": 1, "skipped": 0, "error": None}
    assert db.scalar(select(MarketNews.id)) is not None

    second = asyncio.run(collect_source(db, source, fetcher=fetcher))
    assert second["stored"] == 0
    assert second["skipped"] == 1
    assert len(db.scalars(select(MarketNews)).all()) == 1

    history = health_history(db, source.id)
    assert len(history) == 2
    assert all(row.ok is True for row in history)
    assert source.last_success_at is not None
    db.close()


def test_collector_writes_failure_health_for_http_error() -> None:
    db = make_db()
    source = enabled_source(db)

    async def fetcher(url: str, headers: dict[str, str]) -> tuple[int, str]:
        return 503, "unavailable"

    result = asyncio.run(collect_source(db, source, fetcher=fetcher))
    assert result["ok"] is False
    assert result["error"] == "http_error"
    health = db.scalar(select(IntelligenceSourceHealth))
    assert health is not None
    assert health.ok is False
    assert health.http_status == 503
    db.close()


def test_collector_writes_failure_health_for_parse_and_fetch_errors() -> None:
    db = make_db()
    source = enabled_source(db, "federal_reserve")

    async def bad_xml(url: str, headers: dict[str, str]) -> tuple[int, str]:
        return 200, "<rss><channel><item>"

    result = asyncio.run(collect_source(db, source, fetcher=bad_xml))
    assert result["error"] == "parse_failed"

    async def boom(url: str, headers: dict[str, str]) -> tuple[int, str]:
        raise RuntimeError("network down")

    result = asyncio.run(collect_source(db, source, fetcher=boom))
    assert result["error"] == "fetch_failed"
    db.close()


def test_calendar_import_creates_rows_and_normalises_values() -> None:
    db = make_db()
    csv_text = (
        "external_id,title,currency,scheduled_at,country,category,importance,actual,forecast,previous,status\n"
        'us_cpi_2026_12,US CPI,USD,2026-12-27T13:30:00Z,US,inflation,high,"3.2","3.1","2.9",released\n'
        "eu_gdp_2026_q4,EU GDP,EUR,2026-12-27T10:00:00+01:00,EU,gdp,medium,,0.4,0.3,upcoming\n"
    )
    result = import_calendar_csv(db, csv_text)
    assert result == {"provider": "manual", "created": 2, "updated": 0, "skipped": 0, "total": 2}

    rows = {row.external_id: row for row in db.scalars(select(EconomicEvent)).all()}
    assert rows["us_cpi_2026_12"].actual == 3.2
    assert rows["us_cpi_2026_12"].importance == "high"
    assert rows["eu_gdp_2026_q4"].actual is None
    assert rows["eu_gdp_2026_q4"].scheduled_at.replace(tzinfo=UTC).astimezone(UTC).hour == 9
    db.close()


def test_calendar_import_is_idempotent_and_updates_changed_rows() -> None:
    db = make_db()
    csv_text = (
        "external_id,title,currency,scheduled_at,importance,actual\n"
        "us_cpi,US CPI,USD,2026-12-27T13:30:00Z,high,\n"
    )
    assert import_calendar_csv(db, csv_text)["created"] == 1
    assert import_calendar_csv(db, csv_text)["skipped"] == 1

    changed = (
        "external_id,title,currency,scheduled_at,importance,actual\n"
        "us_cpi,US CPI revised,USD,2026-12-27T13:30:00Z,high,3.3\n"
    )
    assert import_calendar_csv(db, changed)["updated"] == 1
    event = db.scalar(select(EconomicEvent))
    assert event.title == "US CPI revised"
    assert event.actual == 3.3

    invalid_importance = (
        "external_id,title,currency,scheduled_at,importance\n"
        "ecb_rate,ECB rate,EUR,2026-12-27T12:00:00Z,unknown\n"
    )
    import_calendar_csv(db, invalid_importance)
    event = db.scalar(select(EconomicEvent).where(EconomicEvent.external_id == "ecb_rate"))
    assert event.importance == "medium"
    db.close()


def test_calendar_import_rejects_missing_columns() -> None:
    db = make_db()
    with pytest.raises(ValueError):
        import_calendar_csv(db, "external_id,title\n1,US CPI\n")
    db.close()


def test_collection_tables_stay_outside_rls() -> None:
    for table in ("market_news", "economic_events"):
        assert Base.metadata.tables.get(table) is not None
        assert table not in RLS_TENANT_TABLES


def test_migration_000055_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_intelligence_collection.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000055_market_intelligence_collection")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {"market_news", "economic_events"} <= tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000055_market_intelligence_collection"

    command.downgrade(config, "20261227_000054_market_intelligence_core")
    tables = set(inspect(engine).get_table_names())
    assert "market_news" not in tables
    assert "economic_events" not in tables
    engine.dispose()
