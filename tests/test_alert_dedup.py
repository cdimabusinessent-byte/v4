"""Focused tests for alert rule deduplication across repeated cycles."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AppUser, Base, TenantNotification
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services import alert_rules as ar
from app.services.tenancy import TenantScope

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


def test_price_rule_does_not_refire_within_cooldown():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    scope = TenantScope(tenant_id=tenant_id)
    ar.create_rule(
        db,
        scope,
        name="Price",
        alert_type="price",
        symbol="EURUSD",
        condition={"operator": "above", "threshold": 1.0},
        cooldown_minutes=60,
    )

    first = ar.check_price_rules(db, scope, "EURUSD", 1.2)
    assert len(first) == 1
    db.commit()

    second = ar.check_price_rules(db, scope, "EURUSD", 1.2)
    assert second == []
    notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == tenant_id)).all()
    assert len(notices) == 1


def test_price_rule_refires_after_cooldown():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    scope = TenantScope(tenant_id=tenant_id)
    created = ar.create_rule(
        db,
        scope,
        name="Price",
        alert_type="price",
        symbol="EURUSD",
        condition={"operator": "above", "threshold": 1.0},
        cooldown_minutes=60,
    )
    # First trigger.
    assert len(ar.check_price_rules(db, scope, "EURUSD", 1.2)) == 1
    db.commit()

    # Age the last trigger beyond cooldown.
    from app.models import AlertRule

    rule = db.get(AlertRule, created["id"])
    assert rule is not None
    rule.last_triggered_at = datetime.now(UTC) - timedelta(hours=2)
    db.add(rule)
    db.commit()

    second = ar.check_price_rules(db, scope, "EURUSD", 1.2)
    assert len(second) == 1
    notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == tenant_id)).all()
    assert len(notices) == 2


def test_signal_rule_dedups():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    scope = TenantScope(tenant_id=tenant_id)
    ar.create_rule(
        db,
        scope,
        name="Signal",
        alert_type="signal",
        symbol="EURUSD",
        condition={"direction": "BUY", "min_confidence": 0.5},
        cooldown_minutes=30,
    )

    assert len(ar.check_signal_rules(db, scope, "EURUSD", "BUY", 0.9)) == 1
    db.commit()
    assert ar.check_signal_rules(db, scope, "EURUSD", "BUY", 0.9) == []


def test_event_rule_dedups():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    scope = TenantScope(tenant_id=tenant_id)
    ar.create_rule(
        db,
        scope,
        name="Event",
        alert_type="event",
        condition={"event_type": "economic_event"},
        cooldown_minutes=15,
    )

    assert len(ar.trigger_event_rules(db, scope, "economic_event", "Event alert", "body")) == 1
    db.commit()
    assert ar.trigger_event_rules(db, scope, "economic_event", "Event alert", "body") == []
