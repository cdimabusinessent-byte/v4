"""P0.7 platform-administrator bootstrap tests.

Platform access is fail-closed: it requires the PLATFORM_ADMIN membership role
AND SAAS_PLATFORM_ADMIN_ENABLED. Registration can only create OWNER members,
so the role must be granted explicitly through the bootstrap command.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import platform_admin
from app.models import Base, TenantAuditEvent, TenantMembership
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(db: Session, email: str) -> dict:
    return MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password="correct-horse-battery-staple",
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )


def _wire_bootstrap(monkeypatch, factory: sessionmaker, *, enabled: bool) -> None:
    settings = SimpleNamespace(saas_platform_admin_enabled=enabled)
    monkeypatch.setattr(platform_admin, "get_settings", lambda: settings)
    monkeypatch.setattr(platform_admin, "ensure_database_schema", lambda: None)
    monkeypatch.setattr(platform_admin, "SessionLocal", factory)


def test_registration_only_creates_owner_memberships() -> None:
    db, _ = _database()
    _register(db, "owner@example.com")
    membership = db.scalar(select(TenantMembership))
    assert membership is not None
    assert membership.role == "OWNER"
    db.close()


def test_platform_admin_bootstrap_is_blocked_when_flag_is_disabled(monkeypatch) -> None:
    db, factory = _database()
    _register(db, "owner@example.com")
    db.close()
    _wire_bootstrap(monkeypatch, factory, enabled=False)

    with pytest.raises(SystemExit) as excinfo:
        platform_admin.set_platform_admin("owner@example.com", enabled=True)
    assert "SAAS_PLATFORM_ADMIN_ENABLED" in str(excinfo.value)


def test_platform_admin_bootstrap_grants_audits_and_revokes(monkeypatch) -> None:
    db, factory = _database()
    registered = _register(db, "operator@example.com")
    db.close()
    _wire_bootstrap(monkeypatch, factory, enabled=True)

    granted = platform_admin.set_platform_admin("operator@example.com", enabled=True)
    assert granted["role"] == "PLATFORM_ADMIN"
    assert granted["changed"] == "true"
    assert granted["tenant_id"] == registered["user"]["tenant_id"]

    with factory() as check:
        membership = check.scalar(select(TenantMembership))
        assert membership is not None and membership.role == "PLATFORM_ADMIN"
        audit = check.scalar(select(TenantAuditEvent))
        assert audit is not None
        assert audit.action == "PLATFORM_ADMIN_GRANTED"
        assert audit.tenant_id == registered["user"]["tenant_id"]

    idempotent = platform_admin.set_platform_admin("operator@example.com", enabled=True)
    assert idempotent["changed"] == "false"

    revoked = platform_admin.set_platform_admin("operator@example.com", enabled=False)
    assert revoked["role"] == "OWNER"
    assert revoked["changed"] == "true"

    with factory() as check:
        membership = check.scalar(select(TenantMembership))
        assert membership is not None and membership.role == "OWNER"
        actions = [row.action for row in check.scalars(select(TenantAuditEvent)).all()]
        assert "PLATFORM_ADMIN_GRANTED" in actions
        assert "PLATFORM_ADMIN_REVOKED" in actions


def test_platform_admin_bootstrap_rejects_unknown_email(monkeypatch) -> None:
    db, factory = _database()
    db.close()
    _wire_bootstrap(monkeypatch, factory, enabled=True)

    with pytest.raises(SystemExit) as excinfo:
        platform_admin.set_platform_admin("missing@example.com", enabled=True)
    assert "No user found" in str(excinfo.value)
