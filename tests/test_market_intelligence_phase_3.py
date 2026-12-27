"""Phase 3 tests for the Market Intelligence Engine.

Covers the scheduled refresh pass, the disabled default, the deterministic
classifier, the impact score, currency strength, anomaly detection and
migration 000056.
"""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.main import create_app, run_intelligence_refresh_once
from app.models import Base
from app.models.intelligence import CurrencyStrengthSnapshot, MarketAnomaly, MarketNews
from app.services.intelligence import (
    classify_text,
    collect_strength,
    detect_anomalies,
    impact_score,
    log_return,
    refresh_once,
    seed_sources,
    set_source_enabled,
    solve_strength,
)
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]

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


def settings_for(**overrides: object) -> SimpleNamespace:
    values = {"intelligence_enabled": True, "intelligence_source_timeout_seconds": 1.0}
    values.update(overrides)
    return SimpleNamespace(**values)


def enable_ecb(db: Session) -> None:
    seed_sources(db)
    set_source_enabled(db, "ecb", True, reviewed_at=datetime(2026, 12, 27, 12, 0, tzinfo=UTC))


def test_scheduled_pass_collects_a_due_source_once() -> None:
    db = make_db()
    enable_ecb(db)
    calls: list[str] = []

    async def fetcher(url: str, headers: dict[str, str]) -> tuple[int, str]:
        calls.append(url)
        return 200, ATOM

    first = asyncio.run(run_intelligence_refresh_once(settings_for(), lambda: db, fetcher=fetcher))
    assert first["skipped"] == 0
    assert first["due"] == 1
    assert first["stored"] == 1
    assert first["failed"] == 0
    assert len(calls) == 1

    # The health row pushed the next attempt out, so a second pass has no work.
    second = asyncio.run(run_intelligence_refresh_once(settings_for(), lambda: db, fetcher=fetcher))
    assert second["due"] == 0
    assert second["sources"] == []
    assert len(calls) == 1
    assert db.scalar(select(func.count()).select_from(MarketNews)) == 1
    db.close()


def test_refresh_pass_is_skipped_when_engine_is_off() -> None:
    db = make_db()
    enable_ecb(db)

    async def fetcher(url: str, headers: dict[str, str]) -> tuple[int, str]:  # pragma: no cover
        raise AssertionError("a disabled engine must not fetch")

    result = asyncio.run(run_intelligence_refresh_once(settings_for(intelligence_enabled=False), lambda: db, fetcher=fetcher))
    assert result["skipped"] == 1
    assert result["reason"] == "intelligence_disabled"
    assert result["enabled"] is False
    assert db.scalar(select(func.count()).select_from(MarketNews)) == 0

    direct = asyncio.run(refresh_once(db, settings_for(intelligence_enabled=False), fetcher=fetcher))
    assert direct["enabled"] is False
    db.close()


def test_refresh_endpoint_is_wired_for_platform_admin() -> None:
    app = create_app()
    paths = {route.path for route in app.routes}
    assert "/api/intelligence/refresh" in paths


def test_classifier_maps_known_headlines() -> None:
    fed = classify_text(
        "Federal Reserve issues FOMC statement",
        "The Committee decided to maintain the target range for the federal funds rate.",
        source_code="federal_reserve",
    )
    assert fed.category == "monetary_policy"
    assert fed.currencies == ("USD",)
    assert fed.primary_currency == "USD"
    assert fed.confidence >= 0.55
    assert fed.ai_recommended is False

    ecb = classify_text("ECB keeps rates unchanged", "Inflation outlook is unchanged.", source_code="ecb")
    assert ecb.category == "monetary_policy"
    assert ecb.primary_currency == "EUR"

    cpi = classify_text("US CPI rises 3.2% in December", source_code="us_bls")
    assert cpi.category == "inflation"
    assert cpi.primary_currency == "USD"
    assert cpi.sentiment == "positive"


def test_classifier_reports_missing_values_instead_of_zero() -> None:
    unknown = classify_text("How to bake bread at home")
    assert unknown.category == "other"
    assert unknown.currencies == ()
    assert unknown.primary_currency == ""
    assert unknown.confidence == 0.0
    assert unknown.ai_recommended is False


def test_impact_score_keeps_missing_factors_missing() -> None:
    unconfirmed = impact_score(
        importance="high",
        actual=3.2,
        forecast=3.1,
        source_code="us_bls",
        category="inflation",
    )
    assert unconfirmed["score"] is None
    assert "market_confirmation" in unconfirmed["missing_factors"]
    assert unconfirmed["surprise_sign"] == "above"
    assert unconfirmed["surprise"] == pytest.approx(0.1, abs=1e-6)
    assert unconfirmed["direction"] == "unavailable"

    confirmed = impact_score(
        importance="high",
        actual=3.2,
        forecast=3.1,
        source_code="us_bls",
        market_confirmation=0.8,
    )
    assert confirmed["score"] is not None
    assert 0.0 < confirmed["score"] <= 1.0
    assert confirmed["factors"]["importance_weight"] == 0.8
    # 0.1 over a 3.1 forecast is 3.2% of forecast: 0.3226 of the 10% full scale.
    assert confirmed["factors"]["surprise_factor"] == pytest.approx(0.3226, abs=1e-3)


def test_impact_score_reports_no_surprise_without_forecast() -> None:
    missing = impact_score(
        importance="critical",
        actual=None,
        forecast=None,
        source_code="ecb",
        market_confirmation=0.5,
    )
    assert missing["score"] is None
    assert missing["surprise"] is None
    assert missing["surprise_sign"] == "unavailable"
    assert "surprise_factor" in missing["missing_factors"]

    below = impact_score(
        importance="medium",
        actual=0.1,
        forecast=0.2,
        source_code="ecb",
        market_confirmation=0.5,
    )
    assert below["surprise_sign"] == "below"
    assert below["surprise"] < 0


STRENGTHS = {"USD": 0.5, "EUR": 0.3, "GBP": 0.1, "JPY": -0.4, "CHF": -0.1, "CAD": -0.2, "AUD": 0.0, "NZD": -0.2}


def test_strength_ranks_synthetic_pairs() -> None:
    returns = {
        "EURUSD": STRENGTHS["EUR"] - STRENGTHS["USD"],
        "GBPUSD": STRENGTHS["GBP"] - STRENGTHS["USD"],
        "USDJPY": STRENGTHS["USD"] - STRENGTHS["JPY"],
        "USDCHF": STRENGTHS["USD"] - STRENGTHS["CHF"],
        "USDCAD": STRENGTHS["USD"] - STRENGTHS["CAD"],
        "AUDUSD": STRENGTHS["AUD"] - STRENGTHS["USD"],
        "NZDUSD": STRENGTHS["NZD"] - STRENGTHS["USD"],
    }
    result = solve_strength(returns, timeframe="H1")
    assert result["available"] is True
    assert result["ranking"][0] == "USD"
    assert result["ranking"][-1] == "JPY"
    assert result["currencies"]["USD"]["rank"] == 1
    assert set(result["currencies"]) == set(STRENGTHS)
    assert result["missing"] == []
    assert result["confidence"] > 0.5


def test_strength_reports_missing_pairs_and_missing_data() -> None:
    partial = solve_strength({"EURUSD": -0.2})
    assert partial["available"] is True
    assert partial["used_pairs"] == ["EURUSD"]
    assert "NZD" in partial["missing"]
    assert "GBP" in partial["missing"]

    empty = solve_strength({})
    assert empty["available"] is False
    assert empty["reason"] == "no_pair_returns"
    assert empty["currencies"] == {}
    assert empty["confidence"] == 0.0

    unavailable = solve_strength({"EURUSD": None})
    assert unavailable["available"] is False


def test_collect_strength_skips_a_failed_pair() -> None:
    candles = [{"open": 1.0}]

    async def reader(symbol: str, interval: str, limit: int) -> list[list[float]]:
        if symbol == "GBPUSD":
            raise RuntimeError("no data")
        return [[0, 1.0, 1.1, 0.9, 1.0 + (0.001 if symbol.startswith("EUR") else 0.0)] for _ in range(2)]

    result = asyncio.run(collect_strength(reader, symbols=("EURUSD", "GBPUSD", "USDJPY"), timeframe="H1"))
    assert result["failed_pairs"] == ["GBPUSD"]
    assert "GBPUSD" in result["missing_pairs"]
    assert result["available"] is True
    assert candles  # the fixture stays honest about its shape


def _calm_candles(count: int = 60) -> list[list[float]]:
    rows: list[list[float]] = []
    for index in range(count):
        base = 1.1000 + 0.0002 * math.sin(index)
        span = 0.0005 + 0.0002 * math.sin(index * 1.7)
        rows.append(
            [
                index,
                base,
                base + span,
                base - span,
                base + 0.0001 * math.sin(index * 2.1),
                100 + 10 * math.sin(index * 1.3),
            ]
        )
    return rows


def test_anomaly_detection_flags_a_spike_with_expiry() -> None:
    candles = _calm_candles()
    candles.append([60, 1.1000, 1.1700, 1.0900, 1.1600, 900])
    found = detect_anomalies(
        candles,
        symbol="EURUSD",
        timeframe="1h",
        detected_at=datetime(2026, 12, 27, 12, 5, tzinfo=UTC),
        expires_minutes=60,
        cooldown_minutes=30,
    )
    kinds = {item["kind"] for item in found}
    assert "volatility" in kinds
    assert "volume" in kinds
    for item in found:
        assert item["expires_at"]
        assert item["severity"] in {"low", "medium", "high", "critical"}
        assert item["measurements"]["z_score"] >= 2.5
        assert item["bucket"] == "20261227T1200"
        assert item["baseline_window"] >= 10


def test_anomaly_detection_is_quiet_on_a_calm_series() -> None:
    calm = _calm_candles(80)
    assert detect_anomalies(calm, symbol="EURUSD") == []


def test_anomaly_spread_check_uses_its_own_baseline() -> None:
    spreads = [1.0 + 0.1 * math.sin(index * 1.9) for index in range(60)] + [6.0]
    found = detect_anomalies(
        _calm_candles(61), symbol="EURUSD", spreads=spreads, detected_at=datetime(2026, 12, 27, 12, 5, tzinfo=UTC)
    )
    assert any(item["kind"] == "spread" for item in found)


def test_log_return_reads_the_close_column() -> None:
    assert log_return([[0, 1.0, 1.0, 1.0, 1.0], [1, 1.0, 1.0, 1.0, 2.0]]) == pytest.approx(math.log(2))
    assert log_return([[0, 1.0, 1.0, 1.0, 1.0]]) is None


def test_analysis_tables_stay_outside_rls() -> None:
    for table in ("currency_strength_snapshots", "market_anomalies"):
        assert Base.metadata.tables.get(table) is not None
        assert table not in RLS_TENANT_TABLES
    assert CurrencyStrengthSnapshot.__tablename__ == "currency_strength_snapshots"
    assert MarketAnomaly.__tablename__ == "market_anomalies"


def test_migration_000056_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_intelligence_analysis.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261227_000056_market_intelligence_analysis")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {"currency_strength_snapshots", "market_anomalies"} <= tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261227_000056_market_intelligence_analysis"

    command.downgrade(config, "20261227_000055_market_intelligence_collection")
    tables = set(inspect(engine).get_table_names())
    assert "currency_strength_snapshots" not in tables
    assert "market_anomalies" not in tables
    engine.dispose()
