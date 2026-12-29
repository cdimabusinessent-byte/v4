"""Saved MT5 profile edit tests (TODO item 3)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import Base, Mt5Profile, Tenant
from app.schemas import Mt5ProfileUpdateRequest
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope

_TEST_KEY = Fernet.generate_key().decode()


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _settings() -> Settings:
    return Settings(mt5_profile_encryption_key=_TEST_KEY)


def _scope(tenant_id: str = "tenant-a") -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _tenant(db, tenant_id: str = "tenant-a") -> TenantScope:
    db.add(Tenant(id=tenant_id, name=tenant_id.upper()))
    db.commit()
    return _scope(tenant_id)


def _profile(db, tenant_id: str = "tenant-a", **overrides) -> Mt5Profile:
    values = {
        "tenant_id": tenant_id,
        "label": "Original",
        "login": 42424242,
        "password_encrypted": Fernet(_TEST_KEY.encode()).encrypt(b"old-pw").decode(),
        "server": "Demo-Server",
        "terminal_path": None,
        "symbols_csv": "EURUSD,GBPUSD",
        "volume_lots": 0.01,
        "is_active": False,
        "verified_trade_mode": 0,
        "verified_login": 42424242,
        "verified_server": "Demo-Server",
        "last_connection_ok": True,
        "last_validated_at": datetime.now(UTC),
    }
    values.update(overrides)
    profile = Mt5Profile(**values)
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


def test_update_profile_changes_fields_and_keeps_the_saved_password(db):
    scope = _tenant(db)
    profile = _profile(db)
    service = Mt5ProfileService(_settings())

    result = service.update_profile(
        db,
        profile.id,
        scope,
        Mt5ProfileUpdateRequest(
            label=" Edited ",
            primary_symbol="GBPUSD",
            symbols=["GBPUSD", "EURUSD"],
            terminal_path="C:/MT5/terminal64.exe",
            volume_lots=0.25,
        ),
    )

    assert result["label"] == "Edited"
    assert result["primary_symbol"] == "GBPUSD"
    assert result["symbols"] == ["GBPUSD", "EURUSD"]
    assert result["terminal_path"] == "C:/MT5/terminal64.exe"
    assert result["volume_lots"] == 0.25
    db.refresh(profile)
    assert service._decrypt_password(profile.password_encrypted) == "old-pw"
    # A new terminal path needs a fresh connection test.
    assert profile.last_connection_ok is None
    assert profile.verified_trade_mode is None


def test_update_profile_encrypts_a_new_password_and_clears_verified_facts(db):
    scope = _tenant(db)
    profile = _profile(db)
    service = Mt5ProfileService(_settings())

    result = service.update_profile(
        db,
        profile.id,
        scope,
        Mt5ProfileUpdateRequest(password="new-pw", server="Real-Server"),
    )

    db.refresh(profile)
    assert service._decrypt_password(profile.password_encrypted) == "new-pw"
    assert profile.server == "Real-Server"
    assert result["last_connection_ok"] is None
    assert profile.verified_trade_mode is None
    assert profile.verified_login is None
    assert profile.verified_server is None


def test_update_profile_does_not_touch_another_tenant(db):
    scope = _tenant(db, "tenant-a")
    _tenant(db, "tenant-b")
    profile = _profile(db, "tenant-b")
    service = Mt5ProfileService(_settings())

    with pytest.raises(ValueError, match="not found"):
        service.update_profile(db, profile.id, scope, Mt5ProfileUpdateRequest(label="Other"))
