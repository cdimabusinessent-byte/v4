from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppUser, PersonalApiKey, Tenant, TenantEntitlement, TenantNotification
from app.services.api_keys import ApiKeyError, create_key, list_keys, revoke_key, verify_key
from app.services.entitlements import PlanRequired
from app.services.notifications import list_notifications, mark_read, notify
from app.services.plans import PLAN_CATALOG
from app.services.tenancy import CurrentPrincipal


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def _tenant(db, slug, plan):
    tenant = Tenant(id=f"tenant-{slug}", name=slug, status="ACTIVE")
    db.add(tenant)
    db.flush()
    spec = PLAN_CATALOG[plan]
    db.add(TenantEntitlement(
        tenant_id=tenant.id, plan_code=plan, status="ACTIVE", source="TEST",
        features_json=json.dumps(list(spec.features)), limits_json=json.dumps(dict(spec.limits)),
    ))
    db.flush()
    return tenant


def _user(db, tenant, email):
    user = AppUser(
        public_id=str(uuid.uuid4()), tenant_id=tenant.id, owner_id=f"owner-{email}",
        email=email, display_name=email.split("@")[0], password_hash="x", is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def _principal(tenant, user):
    return CurrentPrincipal(user_id=user.id, user_public_id=user.public_id, tenant_id=tenant.id, role="OWNER", session_id=1, email=user.email, display_name=user.display_name)


def test_desk_user_creates_key_shown_once_then_hash_only(db):
    tenant = _tenant(db, "desk", "DESK")
    user = _user(db, tenant, "desk@example.com")
    principal = _principal(tenant, user)
    created = create_key(db, principal, "My laptop")
    assert created["key"].startswith("beacon_")
    row = db.query(PersonalApiKey).one()
    assert row.key_hash != created["key"]
    assert created["key"] not in row.key_hash
    assert verify_key(db, principal.scope, created["key"]) is not None
    listed = list_keys(db, principal)
    assert listed["keys"][0]["label"] == "My laptop"
    assert "key" not in listed["keys"][0]
    revoked = revoke_key(db, principal, row.id)
    assert revoked["status"] == "REVOKED"
    assert verify_key(db, principal.scope, created["key"]) is None


def test_paper_user_is_refused_api_keys(db):
    tenant = _tenant(db, "paper", "PAPER")
    user = _user(db, tenant, "paper@example.com")
    principal = _principal(tenant, user)
    with pytest.raises(PlanRequired):
        create_key(db, principal, "Nope")


def test_cross_tenant_key_cannot_be_revoked_or_read(db):
    desk = _tenant(db, "desk2", "DESK")
    other = _tenant(db, "other", "DESK")
    desk_user = _user(db, desk, "desk2@example.com")
    other_user = _user(db, other, "other@example.com")
    created = create_key(db, _principal(desk, desk_user), "Mine")
    row = db.query(PersonalApiKey).one()
    with pytest.raises(ApiKeyError):
        revoke_key(db, _principal(other, other_user), row.id)
    assert verify_key(db, _principal(other, other_user).scope, created["key"]) is None


def test_notifications_are_tenant_scoped_and_markable_read(db):
    tenant = _tenant(db, "notes", "PAPER")
    other = _tenant(db, "notes2", "PAPER")
    user = _user(db, tenant, "notes@example.com")
    principal = _principal(tenant, user)
    notify(db, tenant.id, "Trial ends soon", "Two days left.", "BILLING")
    notify(db, other.id, "Other tenant", "Secret.", "INFO")
    db.commit()
    listed = list_notifications(db, principal.scope)
    assert listed["unread_count"] == 1
    assert listed["notifications"][0]["title"] == "Trial ends soon"
    row = db.query(TenantNotification).filter_by(tenant_id=tenant.id).one()
    marked = mark_read(db, principal.scope, row.id)
    assert marked["is_read"] is True
    assert list_notifications(db, principal.scope)["unread_count"] == 0


def test_public_pages_render_without_login():
    from app.main import create_app

    app = create_app()
    # Lifespan does not run in this client; give it the settings the
    # handlers read, the same way other page tests do.
    from app.config import get_settings
    app.state.settings = get_settings()
    client = TestClient(app)
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 200
    assert "Sign in" in home.text
    assert "Command Center" in home.text
    status = client.get("/status")
    assert status.status_code == 200
    assert status.json()["status"] == "operational"
    legal = client.get("/privacy")
    assert legal.status_code == 200
    assert "Privacy" in legal.text
