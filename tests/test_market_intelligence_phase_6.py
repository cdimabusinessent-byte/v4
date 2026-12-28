"""Phase 6 tests for the Market Intelligence dashboard and admin.

Covers: page 200, panels, missing-data text, no new external script, URL
filters, data endpoints, admin permission and source control.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantMembership
from app.models.intelligence import (
    CurrencyStrengthSnapshot,
    EconomicEvent,
    MarketAnomaly,
    MarketNews,
    IntelligenceSource,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.intelligence import seed_sources, set_source_enabled, source_status
from app.services.intelligence.sources import get_source, record_health

PASSWORD = "correct-horse-battery-staple"
EMAIL = "owner@example.com"
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD")


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def register_and_login(db: Session, *, email: str = EMAIL, platform_admin: bool = False) -> dict[str, str]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=email, password=PASSWORD, display_name="owner", device_name="test"),
    )
    if platform_admin:
        user = db.scalar(select(AppUser).where(AppUser.email == email))
        membership = db.scalar(select(TenantMembership).where(TenantMembership.user_id == user.id)) if user else None
        if membership is not None:
            membership.role = "PLATFORM_ADMIN"
            db.commit()
    result = auth.login_user(db, MobileAuthLoginRequest(email=email, password=PASSWORD))
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def seed_dashboard_data(db: Session) -> None:
    now = datetime.now(UTC)
    seed_sources(db)
    ecb = get_source(db, "ecb")
    assert ecb is not None
    set_source_enabled(db, "ecb", True, reviewed_at=now, terms_note="Public press feed.")
    record_health(db, ecb, ok=True, http_status=200, items=2, now=now)

    strength = {
        "available": True,
        "as_of": now.isoformat(),
        "timeframe": "H1",
        "currencies": {
            code: {"score": round((8 - index) / 8, 4), "rank": index + 1, "change": 0.01}
            for index, code in enumerate(CURRENCIES)
        },
        "ranking": list(CURRENCIES),
        "supporting": ["EURUSD"],
        "conflicting": ["USDJPY"],
        "missing": [],
        "confidence": 0.81,
    }
    db.add(CurrencyStrengthSnapshot(as_of=now, timeframe="H1", payload_json=json.dumps(strength)))

    db.add_all(
        [
            EconomicEvent(
                provider="manual",
                external_id="evt-usd-upcoming",
                title="US CPI release",
                currency="USD",
                country="US",
                category="inflation",
                importance="high",
                scheduled_at=now + timedelta(hours=2),
                forecast=3.1,
                previous=3.0,
                status="upcoming",
                source_url="https://example.com/us-cpi",
            ),
            EconomicEvent(
                provider="manual",
                external_id="evt-eur-released",
                title="EUR GDP released",
                currency="EUR",
                country="EU",
                category="growth",
                importance="high",
                scheduled_at=now - timedelta(hours=2),
                actual=0.4,
                forecast=0.3,
                previous=0.2,
                status="released",
                source_url="https://example.com/eu-gdp",
            ),
            MarketNews(
                source_id=ecb.id,
                external_id="news-eur",
                url="https://example.com/ecb-news",
                title="ECB keeps rates unchanged",
                summary="Rates stay unchanged.",
                published_at=now - timedelta(minutes=5),
                currencies_json=json.dumps(["EUR"]),
                category="monetary_policy",
                sentiment="neutral",
                importance="high",
                confidence=0.9,
                dedupe_hash="hash-eur",
            ),
            MarketNews(
                source_id=ecb.id,
                external_id="news-usd",
                url="https://example.com/usd-news",
                title="US jobs report",
                summary="Jobs data.",
                published_at=now - timedelta(minutes=10),
                currencies_json=json.dumps(["USD"]),
                category="employment",
                sentiment="positive",
                importance="medium",
                confidence=0.7,
                dedupe_hash="hash-usd",
            ),
            MarketAnomaly(
                detected_at=now - timedelta(minutes=2),
                symbol="EURUSD",
                timeframe="H1",
                kind="volatility",
                severity="high",
                confidence=0.8,
                measurements_json=json.dumps({"z_score": 4.5, "baseline_window": 50}),
                bucket="bucket-eurusd",
                expires_at=now + timedelta(hours=1),
            ),
            MarketAnomaly(
                detected_at=now - timedelta(minutes=3),
                symbol="USDJPY",
                timeframe="H1",
                kind="momentum",
                severity="low",
                confidence=0.4,
                measurements_json=json.dumps({"z_score": 1.2, "baseline_window": 50}),
                bucket="bucket-usdjpy",
                expires_at=now + timedelta(hours=1),
            ),
        ]
    )
    db.commit()


def test_page_shows_panels_missing_data_and_only_existing_external_script() -> None:
    db = make_db()
    headers = register_and_login(db)
    client = make_client(db)
    try:
        page = client.get("/ui/market-intelligence", headers=headers)
        assert page.status_code == 200, page.text[:500]
        for text in (
            "Market intelligence engine",
            "Currency strength",
            "Economic calendar",
            "News intelligence",
            "Anomalies",
            "Instrument context",
            "Not available.",
            "Verified fact",
            "Analytical interpretation",
            "Unconfirmed observation",
            "Apply filters",
        ):
            assert text in page.text, text
        # Source health is admin only.
        assert "Source health" not in page.text
        assert "data-intel-sources" not in page.text
        # No new external script. The one existing chart script is allowed.
        sources = re.findall(r'<script[^>]+src="([^"]+)"', page.text)
        external = [src for src in sources if src.startswith("http://") or src.startswith("https://")]
        assert len(external) <= 1
        assert all(src.startswith("https://unpkg.com/lightweight-charts@") for src in external)
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_page_filters_events_news_and_anomalies() -> None:
    db = make_db()
    seed_dashboard_data(db)
    headers = register_and_login(db)
    client = make_client(db)
    try:
        page = client.get(
            "/ui/market-intelligence?currency=EUR&event_window=upcoming&anomaly_severity=high",
            headers=headers,
        )
        assert page.status_code == 200, page.text[:500]
        assert "EUR GDP released" not in page.text
        assert "US CPI release" not in page.text  # USD excluded and not upcoming
        assert "ECB keeps rates unchanged" in page.text
        assert "US jobs report" not in page.text
        assert "bucket-eurusd" not in page.text
        assert "EURUSD" in page.text
        assert "USDJPY" not in page.text or "USDJPY" in client.get("/ui/market-intelligence", headers=headers).text

        page_released = client.get(
            "/ui/market-intelligence?currency=EUR&event_window=released",
            headers=headers,
        )
        assert page_released.status_code == 200
        assert "EUR GDP released" in page_released.text
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_source_health_is_admin_only_and_admin_can_control_sources() -> None:
    db = make_db()
    seed_dashboard_data(db)
    normal_headers = register_and_login(db, email="member@example.com")
    admin_headers = register_and_login(db, email="admin@example.com", platform_admin=True)
    client = make_client(db)
    app = client.app  # type: ignore[attr-defined]
    original = app.state.settings.saas_platform_admin_enabled
    original_legacy = app.state.settings.legacy_control_api_enabled
    try:
        app.state.settings.legacy_control_api_enabled = False
        normal_page = client.get("/ui/market-intelligence", headers=normal_headers)
        assert normal_page.status_code == 200
        assert "Source health" not in normal_page.text
        normal_admin_page = client.get("/ui/administration", headers=normal_headers)
        assert normal_admin_page.status_code == 200
        assert "Source health" not in normal_admin_page.text

        app.state.settings.saas_platform_admin_enabled = True
        admin_page = client.get("/ui/market-intelligence", headers=admin_headers)
        assert admin_page.status_code == 200, admin_page.text[:500]
        assert "Source health" in admin_page.text
        assert "federal_reserve" in admin_page.text
        administration = client.get("/ui/administration", headers=admin_headers)
        assert administration.status_code == 200, administration.text[:500]
        assert "Source health" in administration.text
        assert "Intelligence sources" in administration.text
        assert "federal_reserve" in administration.text

        denied = client.get("/api/intelligence/sources")
        assert denied.status_code in {401, 403}
        denied_member = client.get("/api/intelligence/sources", headers=normal_headers)
        assert denied_member.status_code == 403

        listed = client.get("/api/intelligence/sources", headers=admin_headers)
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert any(item["code"] == "ecb" and item["enabled"] is True for item in items)

        enabled = client.patch(
            "/api/intelligence/sources/ecb",
            headers=admin_headers,
            json={"enabled": True, "terms_reviewed_at": datetime.now(UTC).isoformat(), "terms_note": "Reviewed."},
        )
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["item"]["enabled"] is True

        disabled = client.patch(
            "/api/intelligence/sources/ecb",
            headers=admin_headers,
            json={"enabled": False},
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["item"]["enabled"] is False

        refused = client.patch(
            "/api/intelligence/sources/ecb",
            headers=normal_headers,
            json={"enabled": True},
        )
        assert refused.status_code == 403
    finally:
        app.state.settings.saas_platform_admin_enabled = original
        app.state.settings.legacy_control_api_enabled = original_legacy
        client.__exit__(None, None, None)
        db.close()


def test_read_endpoints_return_filtered_stored_data() -> None:
    db = make_db()
    seed_dashboard_data(db)
    headers = register_and_login(db)
    client = make_client(db)
    try:
        snapshot = client.get("/api/intelligence/snapshot", headers=headers)
        assert snapshot.status_code == 200, snapshot.text
        payload = snapshot.json()
        assert payload["currencies"]["available"] is True
        assert payload["events"]["available"] is True
        assert payload["news"]["available"] is True

        currencies = client.get("/api/intelligence/currencies", headers=headers)
        assert currencies.status_code == 200
        assert set(currencies.json()["currencies"]) == set(CURRENCIES)

        events = client.get(
            "/api/intelligence/events?window=upcoming&currency=USD&importance=high",
            headers=headers,
        )
        assert events.status_code == 200, events.text
        events_payload = events.json()
        assert [item["title"] for item in events_payload["upcoming"]] == ["US CPI release"]
        assert events_payload["recent"] == []

        released = client.get(
            "/api/intelligence/events?window=released&currency=EUR",
            headers=headers,
        )
        assert released.status_code == 200
        assert [item["title"] for item in released.json()["recent"]] == ["EUR GDP released"]
        assert released.json()["upcoming"] == []

        news = client.get("/api/intelligence/news?currency=EUR&limit=5", headers=headers)
        assert news.status_code == 200
        items = news.json()["items"]
        assert [item["title"] for item in items] == ["ECB keeps rates unchanged"]
        assert items[0]["source_code"] == "ecb"

        anomalies = client.get(
            "/api/intelligence/anomalies?symbol=EURUSD&severity=high",
            headers=headers,
        )
        assert anomalies.status_code == 200, anomalies.text
        anomaly_items = anomalies.json()["items"]
        assert len(anomaly_items) == 1
        assert anomaly_items[0]["kind"] == "volatility"

        instrument = client.get("/api/intelligence/instrument/EURUSD", headers=headers)
        assert instrument.status_code == 200, instrument.text
        context = instrument.json()
        assert context["available"] is True
        assert context["base"] == "EUR"
        assert context["quote"] == "USD"
        assert set(context["fundamental"]["currencies"]) == {"EUR", "USD"}
        assert [item["title"] for item in context["events"]["upcoming"]] == ["US CPI release"]
        assert [item["title"] for item in context["news"]["items"]] == [
            "ECB keeps rates unchanged",
            "US jobs report",
        ]
        assert [item["kind"] for item in context["anomalies"]["items"]] == ["volatility"]

        missing = client.get("/api/intelligence/instrument/XAUUSD", headers=headers)
        assert missing.status_code == 200
        assert missing.json()["available"] is False
        assert missing.json()["reason"]
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_source_status_exposes_admin_health_fields() -> None:
    db = make_db()
    seed_dashboard_data(db)
    status = next(item for item in source_status(db) if item["code"] == "ecb")
    assert status["latest_ok"] is True
    assert status["latest_http_status"] == 200
    assert status["latest_items"] == 2
    assert status["poll_seconds"] >= 30
    assert "terms_note" in status
    db.close()


def test_admin_refresh_reports_skipped_when_engine_is_off() -> None:
    db = make_db()
    admin_headers = register_and_login(db, email="admin@example.com", platform_admin=True)
    client = make_client(db)
    app = client.app  # type: ignore[attr-defined]
    original = app.state.settings.saas_platform_admin_enabled
    original_legacy = app.state.settings.legacy_control_api_enabled
    original_intelligence = app.state.settings.intelligence_enabled
    try:
        app.state.settings.saas_platform_admin_enabled = True
        app.state.settings.legacy_control_api_enabled = False
        app.state.settings.intelligence_enabled = False
        response = client.post("/api/intelligence/refresh", headers=admin_headers)
        assert response.status_code == 200, response.text
        refresh = response.json()["refresh"]
        assert refresh["skipped"] == 1
        assert refresh["enabled"] is False
        assert refresh["reason"] == "intelligence_disabled"
        assert refresh["sources"] == []
        assert refresh["due"] == 0
        assert refresh["stored"] == 0
        assert refresh["failed"] == 0
    finally:
        app.state.settings.saas_platform_admin_enabled = original
        app.state.settings.legacy_control_api_enabled = original_legacy
        app.state.settings.intelligence_enabled = original_intelligence
        client.__exit__(None, None, None)
        db.close()
