"""Phase 4 tests for the Market Intelligence Engine.

Covers the saved strength snapshot and anomalies of one refresh pass, the
manual endpoint's own database session, the historical event study, the
no-look-ahead rule, skipped windows, overlap flags and migration 000057.
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.api.dependencies import require_platform_write
from app.api.intelligence import build_intelligence_router
from app.models import Base
from app.models.intelligence import (
    CurrencyStrengthSnapshot,
    EconomicEvent,
    HistoricalEventReaction,
    MarketAnomaly,
)
from app.services.intelligence import (
    REACTION_WINDOWS,
    compute_reactions,
    overlapping_event_times,
    refresh_once,
    run_event_study,
    save_strength,
)
from app.services.bot_runtime import build_intelligence_candle_reader
from app.services.intelligence.analysis import (
    ANALYSIS_CANDLE_LIMIT,
    ANALYSIS_INTERVAL,
    FAILURE_STREAK_LIMIT,
    analysis_block_reason,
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


def settings_for(**overrides: object) -> SimpleNamespace:
    values = {"intelligence_enabled": True, "intelligence_source_timeout_seconds": 1.0}
    values.update(overrides)
    return SimpleNamespace(**values)


def _calm_candles(count: int = 60, *, bar_minutes: int = 60, start: datetime | None = None) -> list[list[float]]:
    origin = start or datetime(2026, 12, 20, tzinfo=UTC)
    rows: list[list[float]] = []
    for index in range(count):
        base = 1.1000 + 0.0002 * math.sin(index)
        span = 0.0005 + 0.0002 * math.sin(index * 1.7)
        moment = int((origin + timedelta(minutes=bar_minutes * index)).timestamp())
        rows.append(
            [
                moment,
                base,
                base + span,
                base - span,
                base + 0.0001 * math.sin(index * 2.1),
                100 + 10 * math.sin(index * 1.3),
            ]
        )
    return rows


def _spiked_candles(count: int = 60) -> list[list[float]]:
    rows = _calm_candles(count)
    origin = datetime.fromtimestamp(rows[0][0], tz=UTC)
    last = int((origin + timedelta(hours=count)).timestamp())
    rows.append([last, 1.1000, 1.2000, 1.0000, 1.1900, 5000])
    return rows


def test_refresh_pass_saves_strength_snapshot_and_anomalies() -> None:
    db = make_db()
    calls: list[tuple[str, str, int]] = []

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        calls.append((symbol, interval, limit))
        if symbol == "EURUSD":
            return _spiked_candles()
        return _calm_candles()

    stamp = datetime(2026, 12, 27, 12, 5, tzinfo=UTC)
    result = asyncio.run(refresh_once(db, settings_for(), read_candles=read_candles, now=stamp))

    assert result["enabled"] is True
    assert result["due"] == 0
    analysis = result["analysis"]
    assert analysis["available"] is True
    assert analysis["strength_saved"] is True
    assert analysis["anomalies_saved"] >= 1
    assert len(calls) == 28
    assert calls[0][1:] == (ANALYSIS_INTERVAL, ANALYSIS_CANDLE_LIMIT)

    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 1
    snapshot = db.scalar(select(CurrencyStrengthSnapshot))
    assert snapshot is not None
    assert snapshot.timeframe == "H1"
    assert snapshot.payload_json.startswith("{")
    anomaly = db.scalar(select(MarketAnomaly).where(MarketAnomaly.symbol == "EURUSD"))
    assert anomaly is not None
    assert anomaly.expires_at is not None
    assert anomaly.bucket == "20261227T1200"

    # A second save of the same pass adds no duplicate row.
    strength = asyncio.run(
        refresh_once(db, settings_for(), read_candles=read_candles, now=stamp)
    )["analysis"]
    assert strength["strength_saved"] is False
    assert strength["anomalies_saved"] == 0
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 1
    db.close()


def test_refresh_pass_without_a_reader_reports_missing_analysis() -> None:
    db = make_db()
    result = asyncio.run(
        refresh_once(
            db,
            settings_for(intelligence_candle_cache_enabled=False),
            now=datetime(2026, 12, 27, 12, 5, tzinfo=UTC),
        )
    )
    assert result["enabled"] is True
    assert result["analysis"]["available"] is False
    assert result["analysis"]["reason"] == "no_candle_reader"
    assert result["analysis"]["strength_saved"] is False
    db.close()


def test_mt5_is_allowed_by_default_and_can_be_turned_off() -> None:
    # On deployment MT5 is the market data. The analysis may read it.
    assert analysis_block_reason(settings_for(effective_market_data_provider="mt5")) is None
    assert (
        analysis_block_reason(
            settings_for(effective_market_data_provider="auto", auto_market_data_priority=["mt5", "okx"])
        )
        is None
    )
    assert analysis_block_reason(settings_for(effective_market_data_provider="binance")) is None

    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise AssertionError("a turned-off MT5 read must not run")

    blocked = settings_for(effective_market_data_provider="mt5", intelligence_analysis_allow_mt5=False)
    assert analysis_block_reason(blocked) == "mt5_read_disabled"
    result = asyncio.run(refresh_once(db, blocked, read_candles=read_candles))
    analysis = result["analysis"]
    # The live reader is never called. The pass reads the empty cache only.
    assert analysis["live_read"] == "mt5_read_disabled"
    assert analysis["cache"]["missed"] == 28
    assert analysis["strength_saved"] is False
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 0
    db.close()


def test_analysis_can_be_disabled_by_setting() -> None:
    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise AssertionError("a disabled analysis must not read")

    result = asyncio.run(refresh_once(db, settings_for(intelligence_analysis_enabled=False), read_candles=read_candles))
    assert result["analysis"]["reason"] == "analysis_disabled"
    db.close()


def test_candle_reader_is_built_for_mt5_unless_it_is_turned_off() -> None:
    async def reader(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise AssertionError("the fake reader must not run here")

    def app_for(settings: object) -> SimpleNamespace:
        return SimpleNamespace(
            state=SimpleNamespace(settings=settings, trading_service=SimpleNamespace(get_market_candles=reader))
        )

    assert callable(build_intelligence_candle_reader(app_for(settings_for(effective_market_data_provider="mt5"))))
    assert (
        build_intelligence_candle_reader(
            app_for(settings_for(effective_market_data_provider="mt5", intelligence_analysis_allow_mt5=False))
        )
        is None
    )
    assert callable(build_intelligence_candle_reader(app_for(settings_for(effective_market_data_provider="binance"))))
    assert build_intelligence_candle_reader(SimpleNamespace(state=SimpleNamespace(settings=settings_for(), trading_service=None))) is None


def test_a_slow_pair_times_out_and_the_pass_still_finishes() -> None:
    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        if symbol == "EURUSD":
            await asyncio.sleep(0.5)
        return _calm_candles()

    settings = settings_for(
        effective_market_data_provider="binance",
        intelligence_analysis_pair_timeout_seconds=0.05,
        intelligence_analysis_budget_seconds=5.0,
    )
    result = asyncio.run(refresh_once(db, settings, read_candles=read_candles))
    analysis = result["analysis"]
    assert analysis["timed_out_pairs"] == ["EURUSD"]
    assert analysis["pairs_read"] == 27
    assert analysis["budget_exceeded"] is False
    assert analysis["elapsed_seconds"] < 5.0
    assert analysis["strength_saved"] is True
    db.close()


def test_a_slow_provider_stops_at_the_time_budget() -> None:
    db = make_db()
    calls: list[str] = []

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        calls.append(symbol)
        await asyncio.sleep(0.05)
        return _calm_candles()

    settings = settings_for(
        effective_market_data_provider="binance",
        intelligence_analysis_pair_timeout_seconds=1.0,
        intelligence_analysis_budget_seconds=0.08,
    )
    result = asyncio.run(refresh_once(db, settings, read_candles=read_candles))
    analysis = result["analysis"]
    assert analysis["budget_exceeded"] is True
    assert analysis["skipped_pairs"] + analysis["timed_out_pairs"]
    assert len(calls) < 28
    assert analysis["elapsed_seconds"] < 1.0
    db.close()


def test_a_dead_provider_stops_after_the_failure_streak() -> None:
    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:  # pragma: no cover
        raise RuntimeError("terminal down")

    result = asyncio.run(refresh_once(db, settings_for(effective_market_data_provider="mt5"), read_candles=read_candles))
    analysis = result["analysis"]
    assert analysis["stopped_early"] is True
    assert len(analysis["failed_pairs"]) == FAILURE_STREAK_LIMIT
    assert len(analysis["skipped_pairs"]) == 28 - FAILURE_STREAK_LIMIT
    assert analysis["budget_exceeded"] is False
    assert analysis["elapsed_seconds"] < 1.0
    db.close()


def test_two_mt5_reads_never_open_a_session_at_the_same_time(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    from app.services import mt5 as mt5_module
    from app.services.mt5 import Mt5TradingClient

    class FakeLib:
        def __init__(self) -> None:
            self.active = 0
            self.max_active = 0
            self.guard = threading.Lock()

        def initialize(self, **kwargs: object) -> bool:
            with self.guard:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            time.sleep(0.02)
            return True

        def shutdown(self) -> None:
            with self.guard:
                self.active -= 1

    fake = FakeLib()
    monkeypatch.setattr(mt5_module, "mt5", fake)
    client = Mt5TradingClient(
        SimpleNamespace(
            mt5_terminal_path="C:/Program Files/MetaTrader 5/terminal64.exe",
            mt5_login=0,
            mt5_password="",
            mt5_server="",
            mt5_operation_timeout_seconds=5.0,
        )
    )

    def read() -> None:
        client._execute_with_connection(lambda lib: time.sleep(0.02))

    threads = [threading.Thread(target=read) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert fake.max_active == 1
    assert fake.active == 0


def test_market_data_dict_candles_are_accepted() -> None:
    # TradingService.get_market_candles returns dicts, not rows.
    db = make_db()

    def as_dicts(rows: list[list[float]]) -> list[dict[str, float]]:
        return [
            {"time": row[0], "open": row[1], "high": row[2], "low": row[3], "close": row[4], "volume": row[5]}
            for row in rows
        ]

    async def read_candles(symbol: str, interval: str, limit: int) -> list[dict[str, float]]:
        return as_dicts(_spiked_candles() if symbol == "EURUSD" else _calm_candles())

    result = asyncio.run(
        refresh_once(db, settings_for(effective_market_data_provider="mt5"), read_candles=read_candles)
    )
    analysis = result["analysis"]
    assert analysis["available"] is True
    assert analysis["pairs_read"] == 28
    assert analysis["strength_saved"] is True
    assert analysis["anomalies_saved"] >= 1
    db.close()


def test_refresh_pass_reports_analysis_available_false_when_all_pairs_fail() -> None:
    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        raise RuntimeError("no data")

    result = asyncio.run(refresh_once(db, settings_for(), read_candles=read_candles))
    assert result["analysis"]["available"] is False
    assert len(result["analysis"]["failed_pairs"]) == FAILURE_STREAK_LIMIT
    assert len(result["analysis"]["skipped_pairs"]) == 28 - FAILURE_STREAK_LIMIT
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 0
    db.close()


def test_save_strength_skips_an_unavailable_result() -> None:
    db = make_db()
    assert save_strength(db, {"available": False, "reason": "no_pair_returns"}) is False
    assert db.scalar(select(func.count()).select_from(CurrencyStrengthSnapshot)) == 0
    db.close()


def test_manual_endpoint_uses_its_own_session_and_does_not_close_it() -> None:
    app = FastAPI()
    app.state.settings = settings_for()
    opened: list[object] = []

    class FakeSession:
        closed = False

        def close(self) -> None:
            self.closed = True

    def factory() -> FakeSession:
        session = FakeSession()
        opened.append(session)
        return session

    async def runner(settings: object, session_factory: object, *, fetcher: object = None, read_candles: object = None) -> dict[str, object]:
        session = session_factory()
        assert isinstance(session, FakeSession)
        assert session.closed is False
        session.close()
        return {"enabled": True, "skipped": 0}

    app.include_router(build_intelligence_router(session_factory=factory, refresh_runner=runner))
    app.dependency_overrides[require_platform_write] = lambda: object()

    client = TestClient(app)
    response = client.post("/api/intelligence/refresh")
    assert response.status_code == 200
    assert response.json()["refresh"]["skipped"] == 0
    assert len(opened) == 1
    assert opened[0].closed is True


def make_event(db: Session, when: datetime) -> EconomicEvent:
    event = EconomicEvent(
        provider="manual",
        external_id=f"evt-{int(when.timestamp())}",
        title="US CPI",
        currency="USD",
        category="inflation",
        importance="high",
        scheduled_at=when,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def _minute_candles(start: datetime, count: int, base: float = 1.1000) -> list[list[float]]:
    rows: list[list[float]] = []
    for index in range(count):
        moment = int((start + timedelta(minutes=index)).timestamp())
        price = base + 0.0001 * index
        rows.append([moment, price, price + 0.0002, price - 0.0002, price, 100 + index])
    return rows


def test_reaction_windows_respect_as_of_and_skip_future_data() -> None:
    event_time = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    candles = _minute_candles(event_time - timedelta(minutes=30), 90)
    # A huge move after as_of must never be read.
    cutoff = event_time + timedelta(minutes=20)
    future_moment = int((event_time + timedelta(minutes=25)).timestamp())
    candles.append([future_moment, 1.1000, 2.0000, 1.0000, 1.9000, 9999])

    reactions = compute_reactions(event_time, candles, symbol="EURUSD", as_of=cutoff)
    assert [item["window_minutes"] for item in reactions] == [1, 5, 15]
    # The last close at or before the event is the candle at event - 1 minute.
    assert reactions[0]["price_before"] == pytest.approx(1.1030, abs=1e-4)
    for item in reactions:
        assert item["price_before"] == reactions[0]["price_before"]
        # The 1.9 close after as_of is absent, so the reaction stays small.
        assert item["price_after"] < 1.2000
        assert item["mfe"] < 0.2
        assert item["as_of"] == cutoff.isoformat()
        assert item["overlapping"] is False

    # Dict candles from the market-data path give the same windows.
    dict_candles = [
        {"time": row[0], "open": row[1], "high": row[2], "low": row[3], "close": row[4], "volume": row[5]}
        for row in candles
    ]
    from_dicts = compute_reactions(event_time, dict_candles, symbol="EURUSD", as_of=cutoff)
    assert [item["window_minutes"] for item in from_dicts] == [1, 5, 15]


def test_reaction_windows_skip_a_window_the_data_does_not_support() -> None:
    event_time = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    # Only 20 minutes of data before the event and 10 minutes after it.
    candles = _minute_candles(event_time - timedelta(minutes=20), 30)
    reactions = compute_reactions(
        event_time,
        candles,
        symbol="EURUSD",
        as_of=event_time + timedelta(hours=2),
    )
    assert [item["window_minutes"] for item in reactions] == [1, 5]

    # No candles after the event: nothing is computed.
    before_only = _minute_candles(event_time - timedelta(minutes=20), 20)
    assert compute_reactions(event_time, before_only, symbol="EURUSD") == []
    assert compute_reactions(event_time, [], symbol="EURUSD") == []
    assert len(REACTION_WINDOWS) == 7


def test_overlapping_events_are_flagged() -> None:
    event_time = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    candles = _minute_candles(event_time - timedelta(minutes=30), 120)
    nearby = overlapping_event_times(event_time, [datetime(2026, 12, 27, 12, 30, tzinfo=UTC), datetime(2026, 12, 27, 15, 0, tzinfo=UTC)])
    assert nearby == [datetime(2026, 12, 27, 12, 30, tzinfo=UTC)]

    reactions = compute_reactions(
        event_time, candles, symbol="EURUSD", as_of=event_time + timedelta(hours=1), overlapping=bool(nearby)
    )
    assert reactions
    assert all(item["overlapping"] is True for item in reactions)


def test_event_study_persists_reactions_and_rerun_is_reproducible() -> None:
    db = make_db()
    event_time = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    event = make_event(db, event_time)
    calls: list[tuple[str, str, int]] = []

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        calls.append((symbol, interval, limit))
        return _minute_candles(event_time - timedelta(minutes=30), 120)

    cutoff = event_time + timedelta(minutes=30)
    first = asyncio.run(
        run_event_study(db, event.id, read_candles, symbol="EURUSD", as_of=cutoff, now=cutoff)
    )
    assert first["error"] is None
    assert first["windows"] == [1, 5, 15, 30]
    assert first["saved"] == 4
    assert calls == [("EURUSD", "1m", 5000)]

    rows = list(db.scalars(select(HistoricalEventReaction).order_by(HistoricalEventReaction.window_minutes)))
    assert [row.window_minutes for row in rows] == [1, 5, 15, 30]
    for row in rows:
        assert row.as_of.replace(tzinfo=UTC) == cutoff
        assert row.price_before is not None
        assert row.price_after is not None

    # A rerun with the same as_of updates the same rows and adds no duplicate.
    second = asyncio.run(
        run_event_study(db, event.id, read_candles, symbol="EURUSD", as_of=cutoff, now=cutoff)
    )
    assert second["saved"] == 4
    assert db.scalar(select(func.count()).select_from(HistoricalEventReaction)) == 4
    db.close()


def test_event_study_reports_an_unknown_event_and_a_read_error() -> None:
    db = make_db()

    async def read_candles(symbol: str, interval: str, limit: int) -> list[list[float]]:
        raise RuntimeError("no data")

    missing = asyncio.run(run_event_study(db, 999, read_candles, symbol="EURUSD"))
    assert missing["error"] == "event_not_found"

    event = make_event(db, datetime(2026, 12, 27, 12, 0, tzinfo=UTC))
    failed = asyncio.run(run_event_study(db, event.id, read_candles, symbol="EURUSD"))
    assert failed["error"] == "candles_unavailable"
    assert failed["saved"] == 0
    db.close()


def test_event_reaction_table_stays_outside_rls() -> None:
    assert Base.metadata.tables.get("historical_event_reactions") is not None
    assert "historical_event_reactions" not in RLS_TENANT_TABLES
    assert HistoricalEventReaction.__tablename__ == "historical_event_reactions"


def test_migration_000057_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_intelligence_event_study.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000057_market_intelligence_event_study")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert "historical_event_reactions" in tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000057_market_intelligence_event_study"

    command.downgrade(config, "20261227_000056_market_intelligence_analysis")
    tables = set(inspect(engine).get_table_names())
    assert "historical_event_reactions" not in tables
    engine.dispose()
