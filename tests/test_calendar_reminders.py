"""Focused tests for Market Intelligence calendar reminders."""

from __future__ import annotations

import pathlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.models.intelligence import EconomicEvent, IntelligenceUserPreference
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.intelligence.notifications import notify_high_impact_events
from types import SimpleNamespace

PASSWORD = "correct-horse-battery-staple"


def make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db, email):
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db, email):
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def test_reminder_respects_lead_window():
    db, _ = make_db()
    tenant_id = "t1"
    from app.models import Tenant

    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.add(
        IntelligenceUserPreference(
            tenant_id=tenant_id, notify_events=True, min_importance="high", reminder_lead_minutes=30
        )
    )
    now = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
    # Event 2 hours away: beyond 30-minute lead window.
    db.add(
        EconomicEvent(
            provider="manual",
            external_id="far",
            title="Far event",
            currency="USD",
            importance="high",
            scheduled_at=now + timedelta(hours=2),
        )
    )
    # Event 15 minutes away: within lead window.
    db.add(
        EconomicEvent(
            provider="manual",
            external_id="near",
            title="Near event",
            currency="USD",
            importance="high",
            scheduled_at=now + timedelta(minutes=15),
        )
    )
    db.commit()

    settings = SimpleNamespace(intelligence_notification_throttle_minutes=60)
    created = notify_high_impact_events(db, settings, tenant_id=tenant_id, now=now)
    assert created == 1
    db.close()


def test_reminder_preferences_api_round_trip_and_isolation():
    db, _ = make_db()
    register(db, "a@example.com")
    register(db, "b@example.com")
    client = make_client(db)

    headers_a = login_headers(db, "a@example.com")
    headers_b = login_headers(db, "b@example.com")

    initial = client.get("/api/intelligence/preferences", headers=headers_a)
    assert initial.status_code == 200
    assert initial.json()["reminder_lead_minutes"] == 60

    updated = client.post(
        "/api/intelligence/preferences",
        headers=headers_a,
        json={
            "notify_events": False,
            "notify_anomalies": True,
            "min_importance": "medium",
            "reminder_lead_minutes": 45,
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["notify_events"] is False
    assert updated.json()["reminder_lead_minutes"] == 45

    # Tenant B keeps defaults.
    other = client.get("/api/intelligence/preferences", headers=headers_b)
    assert other.json()["reminder_lead_minutes"] == 60
    assert other.json()["notify_events"] is True

    # Verify A persists.
    again = client.get("/api/intelligence/preferences", headers=headers_a)
    assert again.json()["min_importance"] == "medium"


def test_market_intelligence_page_renders_reminder_controls():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    page = client.get("/ui/market-intelligence", headers=headers)
    assert page.status_code == 200, page.text[:500]
    assert "reminder-save" in page.text
    assert "reminder-lead" in page.text


def test_intelligence_preferences_js_has_no_browser_dialogs():
    root = pathlib.Path(__file__).resolve().parent.parent
    script = (root / "app" / "static" / "js" / "intelligence-preferences.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script
    assert "prompt(" not in script and "alert(" not in script
