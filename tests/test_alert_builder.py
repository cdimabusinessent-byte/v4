"""Focused tests for the alert builder and quiet-hours delivery."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AlertRule, AppUser, Base, NotificationPreference, TenantNotification
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.notifications import notify

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db: Session, email: str) -> dict[str, str]:
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def test_create_list_and_delete_alert_rule():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    created = client.post(
        "/api/me/alert-rules",
        headers=headers,
        json={
            "name": "Price alert",
            "alert_type": "price",
            "symbol": "eurusd",
            "condition": {"operator": "above", "threshold": 1.1},
            "channels": ["in_app", "push"],
        },
    )
    assert created.status_code == 200, created.text
    rule = created.json()["rule"]
    assert rule["alert_type"] == "price"
    assert rule["symbol"] == "EURUSD"
    assert rule["condition"] == {"operator": "above", "threshold": 1.1}
    assert rule["channels"] == ["in_app", "push"]

    listed = client.get("/api/me/alert-rules", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["rules"]) == 1

    rule_id = rule["id"]
    updated = client.patch(
        f"/api/me/alert-rules/{rule_id}",
        headers=headers,
        json={"enabled": False, "clear_expiry": True},
    )
    assert updated.status_code == 200
    assert updated.json()["rule"]["enabled"] is False

    deleted = client.delete(f"/api/me/alert-rules/{rule_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get("/api/me/alert-rules", headers=headers).json()["rules"] == []


def test_alert_rule_validation_rejects_unknown_type():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    response = client.post(
        "/api/me/alert-rules",
        headers=headers,
        json={"name": "Bad", "alert_type": "nonsense", "condition": {}},
    )
    assert response.status_code == 400


def test_alert_rules_are_tenant_isolated():
    db, _ = make_db()
    register(db, "a-owner@example.com")
    register(db, "b-owner@example.com")
    client = make_client(db)

    headers_a = login_headers(db, "a-owner@example.com")
    created = client.post(
        "/api/me/alert-rules",
        headers=headers_a,
        json={"name": "A rule", "alert_type": "event", "condition": {"event_type": "news"}},
    )
    assert created.status_code == 200
    rule_id = created.json()["rule"]["id"]

    headers_b = login_headers(db, "b-owner@example.com")
    assert client.get("/api/me/alert-rules", headers=headers_b).json()["rules"] == []
    assert client.delete(f"/api/me/alert-rules/{rule_id}", headers=headers_b).status_code == 404
    assert client.get("/api/me/alert-rules", headers=headers_a).json()["rules"][0]["name"] == "A rule"


def test_quiet_hours_snooze_notification():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    now = datetime.now(UTC)
    # Window covers the current hour, wrapping if needed.
    start = now.hour
    end = (now.hour + 2) % 24
    if start == end:
        end = (end + 1) % 24
    pref = NotificationPreference(
        tenant_id=tenant_id,
        muted_categories="[]",
        quiet_hours_start=start,
        quiet_hours_end=end,
    )
    db.add(pref)
    db.commit()

    row = notify(db, tenant_id, "Quiet test", "Body", kind="INFO")
    db.commit()
    assert row.snoozed_until is not None
    assert row.snoozed_until > now


def test_price_alert_rule_triggers_notification():
    from app.services.tenancy import TenantScope

    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    scope = TenantScope(tenant_id=tenant_id)
    from app.services import alert_rules as ar

    ar.create_rule(
        db,
        scope,
        name="EURUSD above 1.1",
        alert_type="price",
        symbol="EURUSD",
        condition={"operator": "above", "threshold": 1.0},
    )
    triggered = ar.check_price_rules(db, scope, "EURUSD", 1.2)
    assert len(triggered) == 1

    notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == tenant_id)).all()
    assert len(notices) == 1
    assert notices[0].kind == "PRICE_ALERT"


def test_alerts_page_renders_builder():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    page = client.get("/ui/alerts", headers=headers)
    assert page.status_code == 200
    assert "Alert builder" in page.text
    assert "alert-rule-form" in page.text


def test_alerts_js_has_no_browser_dialogs():
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    script = (root / "app" / "static" / "js" / "alerts.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script
    assert "prompt(" not in script and "alert(" not in script
