"""Free macro data service and wiring (plan point 1)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.analysis.composition import ProfessionalAnalysisService
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.sentiment_bias import create_module as create_sentiment_bias
from app.domain.strategy.modules.base import StrategyContext
from app.models import Base, MacroSnapshot
from app.services.macro_data import (
    MacroDataError,
    MacroDataService,
    compute_macro_bias,
    parse_fomc_calendar_html,
    parse_fred_csv,
    parse_fred_json,
    parse_treasury_real_yield_xml,
)

TREASURY_XML = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
  <entry><content><m:properties>
    <d:NEW_DATE xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">2026-12-01T00:00:00</d:NEW_DATE>
    <d:TC_10YEAR xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">1.80</d:TC_10YEAR>
  </m:properties></content></entry>
  <entry><content><m:properties>
    <d:NEW_DATE xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">2026-12-16T00:00:00</d:NEW_DATE>
    <d:TC_10YEAR xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">2.10</d:TC_10YEAR>
  </m:properties></content></entry>
</feed>
"""

FRED_CSV = """observation_date,T10YIE
2026-11-01,2.20
2026-12-16,2.40
"""

FRED_JSON = """{"observations": [
  {"date": "2026-12-15", "value": "2.40"},
  {"date": "2026-12-16", "value": "2.42"},
  {"date": "2026-12-17", "value": "."}
]}
"""

FOMC_HTML = """
<a href="/monetarypolicy/files/monetary20261216a1.pdf">statement</a>
<a href="/newsevents/pressreleases/monetary20261216a.htm">statement</a>
<a href="/monetarypolicy/fomcpresconf20261216.htm">press</a>
<a href="/monetarypolicy/files/monetary20270127a1.pdf">next</a>
"""


def _db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    return session, engine


def test_parsers_read_treasury_fred_and_fomc_fixtures():
    yields = parse_treasury_real_yield_xml(TREASURY_XML)
    assert yields == [(date(2026, 12, 1), 1.80), (date(2026, 12, 16), 2.10)]

    csv_points = parse_fred_csv(FRED_CSV)
    assert csv_points == [(date(2026, 11, 1), 2.20), (date(2026, 12, 16), 2.40)]

    json_points = parse_fred_json(FRED_JSON)
    assert json_points == [(date(2026, 12, 15), 2.40), (date(2026, 12, 16), 2.42)]

    dates = parse_fomc_calendar_html(FOMC_HTML)
    assert dates == [date(2026, 12, 16), date(2027, 1, 27)]


def test_compute_macro_bias_sign_and_clamp():
    positive = compute_macro_bias(
        {
            "real_yield_change": 0.30,
            "dxy_change_pct": 2.0,
            "breakeven_change": -0.30,
            "fed_funds_change": 0.50,
        }
    )
    assert positive["macro_bias"] == pytest.approx(1.0)
    assert positive["allowed"] is True

    negative = compute_macro_bias({"real_yield_change": -9.0, "dxy_change_pct": -9.0})
    assert negative["macro_bias"] == pytest.approx(-1.0)

    empty = compute_macro_bias({})
    assert empty["macro_bias"] == 0.0

    stand_aside = compute_macro_bias({"real_yield_change": 0.30}, fomc_stand_aside=True)
    assert stand_aside["macro_bias"] == pytest.approx(0.5)
    assert stand_aside["allowed"] is False


def _fake_fetcher(calls: list[str], *, fail_all: bool = False):
    async def _fetch(url: str, headers: dict[str, str]) -> str:
        calls.append(url)
        if fail_all:
            raise RuntimeError("network down")
        if "daily_treasury_real_yield_curve" in url:
            return TREASURY_XML
        if "fomccalendars" in url:
            return FOMC_HTML
        if "T10YIE" in url:
            return FRED_CSV
        if "CPIAUCSL" in url:
            return "observation_date,CPIAUCSL\n2025-11-01,300.0\n2026-11-01,318.0\n"
        if "DFF" in url:
            return "observation_date,DFF\n2026-09-01,4.00\n2026-12-16,4.50\n"
        if "DTWEXBGS" in url:
            return "observation_date,DTWEXBGS\n2026-11-01,120.0\n2026-12-16,123.6\n"
        raise AssertionError(f"unexpected url {url}")

    return _fetch


def test_service_builds_snapshot_and_ignores_future_dates():
    settings = Settings(
        macro_bias_enabled=True, macro_changes_window_bars=1, macro_fed_change_window_bars=1
    )
    clock = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    service = MacroDataService(settings, fetcher=_fake_fetcher([]), clock=lambda: clock)

    snapshot = asyncio.run(service.build_snapshot())

    assert snapshot["real_yield_10y"] == pytest.approx(2.10)
    assert snapshot["dxy_value"] == pytest.approx(123.6)
    assert snapshot["breakeven_10y"] == pytest.approx(2.40)
    assert snapshot["fed_funds"] == pytest.approx(4.50)
    assert snapshot["macro_bias"] != 0.0
    # FOMC date 2026-12-16 is inside 24 hours of the clock, so it is stand-aside.
    assert snapshot["macro_bias_allowed"] is False
    assert snapshot["fomc_next_date"] == datetime(2026, 12, 16, tzinfo=UTC)


def test_refresh_caches_fresh_snapshot_and_force_refreshes():
    settings = Settings(macro_bias_enabled=True, macro_data_ttl_minutes=360)
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    calls: list[str] = []
    service = MacroDataService(settings, fetcher=_fake_fetcher(calls), clock=lambda: now)
    db, engine = _db()
    try:
        first = asyncio.run(service.refresh(db))
        assert first["cached"] is False
        assert len(calls) >= 4

        calls.clear()
        second = asyncio.run(service.refresh(db))
        assert second["cached"] is True
        assert calls == []

        calls.clear()
        forced = asyncio.run(service.refresh(db, force=True))
        assert forced["cached"] is False
        assert len(calls) >= 4
    finally:
        db.close()
        engine.dispose()


def test_stale_snapshot_is_not_used_for_signals():
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    db, engine = _db()
    try:
        db.add(
            MacroSnapshot(
                as_of=datetime(2026, 12, 10, tzinfo=UTC),
                fetched_at=now - timedelta(days=2),
                expires_at=now - timedelta(hours=1),
                macro_bias=0.4,
            )
        )
        db.commit()
        service = MacroDataService(Settings(), clock=lambda: now)
        latest = service.latest(db)
        assert latest is not None
        assert latest["stale_now"] is True
        assert latest["macro_bias"] == pytest.approx(0.4)
    finally:
        db.close()
        engine.dispose()


def test_refresh_raises_when_all_sources_fail():
    settings = Settings()
    service = MacroDataService(settings, fetcher=_fake_fetcher([], fail_all=True))
    db, engine = _db()
    try:
        with pytest.raises(MacroDataError, match="No macro source returned data"):
            asyncio.run(service.refresh(db))
    finally:
        db.close()
        engine.dispose()


def test_fred_api_key_is_redacted_from_stored_errors():
    secret = "test-secret-key-123"
    settings = Settings(macro_bias_enabled=True, fred_api_key=secret)

    async def _fetch(url: str, headers: dict[str, str]) -> str:
        if "daily_treasury" in url:
            return TREASURY_XML
        if "fomccalendars" in url:
            return FOMC_HTML
        raise RuntimeError(f"request failed: {url}")

    service = MacroDataService(settings, fetcher=_fetch)
    snapshot = asyncio.run(service.build_snapshot(date(2026, 12, 17)))
    raw = snapshot["raw_json"]
    assert secret not in raw
    assert "api_key=***" in raw


def _series(length: int = 80) -> dict[str, list[float]]:
    closes = [100.0 + index * 0.05 for index in range(length)]
    return {
        "opens": [value - 0.05 for value in closes],
        "highs": [value + 0.6 for value in closes],
        "lows": [value - 0.6 for value in closes],
        "closes": closes,
        "volumes": [100.0 + index for index in range(length)],
    }


def test_engine_passes_macro_bias_into_sentiment_bias():
    settings = Settings(enabled_strategies="sentiment-bias", macro_bias_enabled=True)
    series = _series()

    bullish = StrategyEngine(settings).evaluate(
        series, "1h", macro_bias=0.6, macro_bias_allowed=True, macro_bias_available=True
    )
    signal = next(item for item in bullish.all_strategies if item.name == "sentiment-bias")
    assert signal.action == "BUY"
    assert "macro" in signal.entry_rule

    stand_aside = StrategyEngine(settings).evaluate(
        series, "1h", macro_bias=0.6, macro_bias_allowed=False, macro_bias_available=True
    )
    signal = next(item for item in stand_aside.all_strategies if item.name == "sentiment-bias")
    assert signal.action == "HOLD"
    assert "FOMC stand-aside" in signal.entry_rule

    # Feed off: the manual input is still used and macro is ignored.
    manual = StrategyEngine(Settings(enabled_strategies="sentiment-bias", news_sentiment_bias="0.6")).evaluate(
        series, "1h", macro_bias=-0.6, macro_bias_available=True
    )
    signal = next(item for item in manual.all_strategies if item.name == "sentiment-bias")
    assert signal.action == "BUY"
    assert "manual" in signal.entry_rule


def test_sentiment_bias_context_uses_macro_score_weight():
    settings = Settings(macro_bias_enabled=True, macro_bias_weight=0.5)
    module = create_sentiment_bias(settings)
    closes = [100.0 + index * 0.05 for index in range(80)]
    context = StrategyContext(
        closes=closes,
        highs=[value + 0.6 for value in closes],
        lows=[value - 0.6 for value in closes],
        volumes=[100.0] * len(closes),
        timeframe="1h",
        atr_pct=0.02,
        price=closes[-1],
        macro_bias=0.6,
        macro_bias_allowed=True,
        macro_bias_available=True,
    )
    signal = module.evaluate(context)
    # 0.6 * 0.5 = 0.30, above the 0.25 threshold, so BUY.
    assert signal.action == "BUY"


def test_analysis_report_reads_macro_snapshot():
    settings = Settings(mt5_symbol="GBPUSD+", mt5_symbols="GBPUSD+", macro_bias_enabled=True)
    macro = {
        "macro_bias": 0.42,
        "proxy_label": "FRED DTWEXBGS (broad dollar index proxy)",
        "as_of": "2026-12-16T00:00:00+00:00",
        "macro_bias_allowed": True,
        "stale": False,
        "stale_now": False,
    }
    service = ProfessionalAnalysisService(settings, mt5_client=None, strategy_engine=None, macro_snapshot=macro)
    summary = service._fundamental_bias_summary()
    assert summary["source"] == "macro"
    assert summary["score"] == pytest.approx(0.42)
    assert "broad dollar index proxy" in summary["summary"]
    assert "2026-12-16" in summary["summary"]


def test_market_intelligence_page_shows_macro_panel_and_reloads():
    from fastapi.testclient import TestClient

    from app.main import create_app, get_db
    from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
    from app.services.auth import MobileAuthService

    db, engine = _db()
    auth = MobileAuthService()
    password = "correct-horse-battery-staple"
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="macro@example.com", password=password, display_name="macro", device_name="test"
        ),
    )
    token = auth.login_user(
        db, MobileAuthLoginRequest(email="macro@example.com", password=password)
    )["session"]["token"]
    now = datetime.now(UTC)
    db.add(
        MacroSnapshot(
            as_of=now,
            source="treasury+fred",
            real_yield_10y=2.10,
            breakeven_10y=2.40,
            cpi_yoy=3.1,
            fed_funds=4.50,
            fomc_next_date=now + timedelta(days=20),
            macro_bias=0.42,
            macro_bias_allowed=True,
            proxy_label="FRED DTWEXBGS (broad dollar index proxy)",
            fetched_at=now,
            expires_at=now + timedelta(hours=6),
        )
    )
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    try:
        headers = {"Authorization": f"Bearer {token}"}
        first = client.get("/ui/market-intelligence", headers=headers)
        assert first.status_code == 200
        assert "data-macro-bias" in first.text
        assert "+0.42" in first.text
        # Reload check: the same data stays visible without a new write.
        second = client.get("/ui/market-intelligence", headers=headers)
        assert second.status_code == 200
        assert "data-macro-bias" in second.text
        assert "FRED DTWEXBGS" in second.text
    finally:
        client.__exit__(None, None, None)
        db.close()
        engine.dispose()
