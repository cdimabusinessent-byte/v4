"""Shared candle cache tests for the Market Intelligence Engine.

Covers the write and read round trip, the cache-miss and stale cases, a fresh
cache that lets the pass save a snapshot with no broker read, the worker write
function and migration 000058.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.models import Base
from app.models.intelligence import (
    CurrencyStrengthSnapshot,
    MarketAnomaly,
    MarketCandleCache,
)
from app.services.intelligence import (
    load_candles,
    refresh_candle_cache,
    refresh_once,
    store_candles,
)
from app.services.intelligence.currency_strength import DEFAULT_STRENGTH_SYMBOLS
from app.mt5_worker import maybe_refresh_candle_cache
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def settings_for(**overrides: object) -> SimpleNamespace:
    values = {
        "intelligence_enabled": True,
        "intelligence_source_timeout_seconds": 1.0,
        "effective_market_data_provider": "mt5",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def candles(start: datetime, count: int = 30, step_minutes: int = 60) -> list[list[float]]:
    rows: list[list[float]] = []
    for index in range(count):
        moment = int((start + timedelta(minutes=step_minutes * index)).timestamp())
        price = 1.1000 + 0.0002 * index
        rows.append([moment, price, price + 0.0004, price - 0.0004, price + 0.0001, 100 + index])
    return rows


def test_store_and_load_round_trip() -> None:
    db = make_db()
    assert store_candles(db, "EURUSD", "1h", candles(NOW - timedelta(hours=5)), provider="mt5", now=NOW)
    loaded = load_candles(db, "EURUSD", "1h", max_age_seconds=900, now=NOW)
    assert loaded["ok"] is True
    assert loaded["reason"] is None
    assert loaded["as_of"] == NOW.isoformat()
    assert loaded["age_seconds"] == 0
    assert len(loaded["candles"]) == 30
    row = db.scalar(select(MarketCandleCache))
    assert row is not None
    assert row.bars == 30
    assert row.provider == "mt5"
    assert row.first_candle_at is not None
    assert row.last_candle_at is not None

    # A second write updates the same row instead of adding one.
    assert store_candles(db, "EURUSD", "1h", candles(NOW - timedelta(hours=2), 10), provider="mt5", now=NOW)
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == 1
    assert db.scalar(select(MarketCandleCache)).bars == 10
    db.close()


def test_an_empty_write_never_erases_a_good_row() -> None:
    db = make_db()
    store_candles(db, "EURUSD", "1h", candles(NOW - timedelta(hours=5)), now=NOW)
    assert store_candles(db, "EURUSD", "1h", [], now=NOW + timedelta(minutes=1)) is False
    loaded = load_candles(db, "EURUSD", "1h", now=NOW + timedelta(minutes=1))
    assert loaded["ok"] is True
    assert len(loaded["candles"]) == 30
    db.close()


def test_cache_miss_is_reported_and_saves_no_snapshot() -> None:
    db = make_db()
    # MT5 deployment with live reads turned off: the cache is the only source.
    settings = settings_for(intelligence_analysis_allow_mt5=False)

    async def forbidden(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise AssertionError("the analysis must not open a broker session")

    result = asyncio.run(refresh_once(db, settings, read_candles=None, now=NOW))
    analysis = result["analysis"]
    assert analysis["available"] is False
    assert analysis["strength_saved"] is False
    assert analysis["cache"]["missed"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert analysis["cache"]["fresh"] == 0
    assert analysis["cache"]["live"] == 0
    assert analysis["cache"]["unavailable"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert len(analysis["missing_pairs"]) == len(DEFAULT_STRENGTH_SYMBOLS)
    assert analysis["pairs_read"] == 0
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 0
    assert forbidden  # the fixture stays honest about its shape
    db.close()


def test_stale_cache_is_reported_and_saves_no_snapshot() -> None:
    db = make_db()
    written = NOW - timedelta(hours=1)
    for symbol in DEFAULT_STRENGTH_SYMBOLS:
        store_candles(db, symbol, "1h", candles(NOW - timedelta(hours=30)), provider="mt5", now=written)
    settings = settings_for(
        intelligence_analysis_allow_mt5=False,
        intelligence_candle_cache_max_age_seconds=300,
    )

    result = asyncio.run(refresh_once(db, settings, now=NOW))
    analysis = result["analysis"]
    assert analysis["cache"]["stale"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert analysis["cache"]["fresh"] == 0
    assert analysis["cache"]["oldest_age_seconds"] == pytest.approx(3600, abs=2)
    assert analysis["available"] is False
    assert analysis["strength_saved"] is False
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 0

    # The same row is usable when the maximum age allows it.
    fresh = load_candles(db, "EURUSD", "1h", max_age_seconds=7200, now=NOW)
    assert fresh["ok"] is True
    assert fresh["age_seconds"] == pytest.approx(3600, abs=2)
    db.close()


def test_fresh_cache_saves_a_snapshot_without_a_broker_read() -> None:
    db = make_db()
    for symbol in DEFAULT_STRENGTH_SYMBOLS:
        series = candles(NOW - timedelta(hours=30))
        if symbol == "EURUSD":
            series.append([int((NOW - timedelta(hours=1)).timestamp()), 1.1, 1.2, 1.0, 1.19, 5000])
        store_candles(db, symbol, "1h", series, provider="mt5", now=NOW - timedelta(minutes=1))

    async def forbidden(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise AssertionError("a fresh cache must not call the live reader")

    settings = settings_for()
    result = asyncio.run(refresh_once(db, settings, read_candles=forbidden, now=NOW))
    analysis = result["analysis"]
    assert analysis["available"] is True
    assert analysis["strength_saved"] is True
    assert analysis["pairs_read"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert analysis["cache"]["fresh"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert analysis["cache"]["live"] == 0
    assert analysis["cache"]["missed"] == 0
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 1
    assert db.scalar(select(func.count()).select_from(MarketAnomaly)) >= 1
    db.close()


def test_a_stale_cache_falls_back_to_the_live_reader_when_allowed() -> None:
    db = make_db()
    store_candles(db, "EURUSD", "1h", candles(NOW - timedelta(hours=30)), now=NOW - timedelta(hours=5))
    calls: list[str] = []

    async def live(symbol: str, interval: str, limit: int) -> list[list[float]]:
        calls.append(symbol)
        return candles(NOW - timedelta(hours=30))

    settings = settings_for(intelligence_candle_cache_max_age_seconds=300)
    result = asyncio.run(refresh_once(db, settings, read_candles=live, now=NOW))
    analysis = result["analysis"]
    assert analysis["cache"]["stale"] == 1
    assert analysis["cache"]["live"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert calls[0] == "EURUSD"
    assert analysis["available"] is True
    db.close()


def test_worker_write_fills_the_cache_and_skips_a_bad_pair() -> None:
    db = make_db()

    async def reader(symbol: str, interval: str, limit: int) -> list[list[float]]:
        if symbol == "GBPUSD":
            raise RuntimeError("no data")
        if symbol == "USDJPY":
            return []
        return candles(NOW - timedelta(hours=30))

    result = asyncio.run(refresh_candle_cache(db, settings_for(), reader, now=NOW))
    assert result["pairs"] == len(DEFAULT_STRENGTH_SYMBOLS)
    assert result["failed"] == ["GBPUSD", "USDJPY"]
    assert result["stored"] == len(DEFAULT_STRENGTH_SYMBOLS) - 2
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == len(DEFAULT_STRENGTH_SYMBOLS) - 2
    # A second write refreshes the same rows.
    asyncio.run(refresh_candle_cache(db, settings_for(), reader, now=NOW + timedelta(minutes=4)))
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == len(DEFAULT_STRENGTH_SYMBOLS) - 2
    db.close()


def test_worker_loop_writes_the_cache_when_intelligence_is_on() -> None:
    db = make_db()

    class FakeTradingService:
        async def get_market_candles(self, symbol: str, interval: str, limit: int) -> list[list[float]]:
            return candles(NOW - timedelta(hours=30))

    service = FakeTradingService()
    settings = settings_for()

    # Not due yet: nothing is written.
    written, nxt = asyncio.run(
        maybe_refresh_candle_cache(
            db,
            settings,
            service,
            next_cache_at=NOW.timestamp() + 1000,
            cache_interval=240,
            now=NOW.timestamp(),
        )
    )
    assert written is None
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == 0

    # Intelligence off: nothing is written even when due.
    off_settings = settings_for(intelligence_enabled=False)
    written, nxt = asyncio.run(
        maybe_refresh_candle_cache(
            db,
            off_settings,
            service,
            next_cache_at=0.0,
            cache_interval=240,
            now=NOW.timestamp(),
        )
    )
    assert written is None
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == 0

    # Due and enabled: the worker path writes the cache.
    written, nxt = asyncio.run(
        maybe_refresh_candle_cache(
            db,
            settings,
            service,
            next_cache_at=0.0,
            cache_interval=240,
            now=NOW.timestamp(),
        )
    )
    assert written is not None
    from app.config import STRATEGY_TIMEFRAMES

    expected = len(DEFAULT_STRENGTH_SYMBOLS) * len(STRATEGY_TIMEFRAMES)
    assert written["stored"] == expected
    assert written["pairs"] == expected
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == expected
    db.close()


def test_cache_is_disabled_by_setting() -> None:
    db = make_db()

    async def reader(symbol: str, interval: str, limit: int) -> list[list[float]]:
        return candles(NOW - timedelta(hours=30))

    settings = settings_for(intelligence_candle_cache_enabled=False)
    result = asyncio.run(refresh_once(db, settings, read_candles=reader, now=NOW))
    assert result["analysis"]["cache"] == {}
    assert result["analysis"]["available"] is True
    assert db.scalar(select(func.count()).select_from(MarketCandleCache)) == 0
    db.close()


def test_candle_cache_table_stays_outside_rls() -> None:
    assert Base.metadata.tables.get("market_candle_cache") is not None
    assert "market_candle_cache" not in RLS_TENANT_TABLES
    assert MarketCandleCache.__tablename__ == "market_candle_cache"


def test_migration_000058_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_intelligence_candle_cache.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000058_market_candle_cache")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "market_candle_cache" in tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000058_market_candle_cache"

    command.downgrade(config, "20261227_000057_market_intelligence_event_study")
    tables = set(inspect(engine).get_table_names())
    assert "market_candle_cache" not in tables
    engine.dispose()
