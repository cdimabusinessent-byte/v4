from __future__ import annotations

from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import pytest

from app.config import Settings
from app.models import Base, Mt5Profile, Tenant, TenantEntitlement
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope, set_database_tenant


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


_TEST_KEY = Fernet.generate_key().decode()


def _settings() -> Settings:
    return Settings(mt5_profile_encryption_key=_TEST_KEY)


def _tenant(db, sample: str) -> TenantScope:
    db.add(Tenant(id=sample, name=sample.upper()))
    db.add(TenantEntitlement(tenant_id=sample, plan_code="TRADER", live_execution_allowed=True))
    db.commit()
    return TenantScope(tenant_id=sample, actor_user_id=1, role="OWNER")


def _profile(db, sample: str) -> Mt5Profile:
    set_database_tenant(db, sample)
    profile = Mt5Profile(
        tenant_id=sample,
        label="P",
        login=42,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server="Demo-Server",
        symbols_csv="EURUSD",
        volume_lots=0.01,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


def test_update_signal_settings_valid_values(db):
    scope = _tenant(db, "t1")
    profile = _profile(db, "t1")
    service = Mt5ProfileService(_settings())
    result = service.update_signal_settings(
        db, profile.id, scope, signal_engine_key="RSI", strategy_execution_mode="Single", confirmed=True
    )
    assert result["signal_engine_key"] == "rsi"
    assert result["strategy_execution_mode"] == "single"


def test_update_signal_settings_none_leaves_values(db):
    scope = _tenant(db, "t2")
    profile = _profile(db, "t2")
    service = Mt5ProfileService(_settings())
    result = service.update_signal_settings(db, profile.id, scope)
    assert result["signal_engine_key"] == "v2"
    assert result["strategy_execution_mode"] == "all"


def test_update_signal_settings_invalid_engine_raises(db):
    scope = _tenant(db, "t3")
    profile = _profile(db, "t3")
    service = Mt5ProfileService(_settings())
    with pytest.raises(ValueError):
        service.update_signal_settings(db, profile.id, scope, signal_engine_key="bogus")


def test_update_signal_settings_invalid_mode_raises(db):
    scope = _tenant(db, "t4")
    profile = _profile(db, "t4")
    service = Mt5ProfileService(_settings())
    with pytest.raises(ValueError):
        service.update_signal_settings(db, profile.id, scope, strategy_execution_mode="many")


def test_update_stores_previous_and_rollback(db):
    scope = _tenant(db, "t5")
    profile = _profile(db, "t5")
    service = Mt5ProfileService(_settings())
    service.update_signal_settings(
        db, profile.id, scope, signal_engine_key="rsi", strategy_execution_mode="single", confirmed=True
    )
    updated = service.get_profile(db, profile.id, scope)
    assert updated.signal_engine_key == "rsi"
    assert updated.previous_signal_engine_key == "v2"
    assert updated.previous_strategy_execution_mode == "all"
    rolled = service.rollback_signal_settings(db, profile.id, scope)
    assert rolled["signal_engine_key"] == "v2"
    assert rolled["strategy_execution_mode"] == "all"
    assert rolled["previous_signal_engine_key"] is None


def test_update_requires_confirmation_for_active_rsi(db):
    scope = _tenant(db, "t6")
    profile = _profile(db, "t6")
    service = Mt5ProfileService(_settings())
    with pytest.raises(ValueError):
        service.update_signal_settings(db, profile.id, scope, signal_engine_key="rsi")


def test_build_worker_settings_reflects_signal_settings(db):
    scope = _tenant(db, "t7")
    profile = _profile(db, "t7")
    service = Mt5ProfileService(_settings())
    service.update_signal_settings(
        db, profile.id, scope, signal_engine_key="ema", strategy_execution_mode="single", confirmed=True
    )
    worker_settings = service.build_worker_settings(db, profile.id, scope)
    assert worker_settings.signal_engine_key == "ema"
    assert worker_settings.strategy_execution_mode == "single"
