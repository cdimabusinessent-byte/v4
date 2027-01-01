"""Tests for exit plan overrides."""

from __future__ import annotations

from app.config import get_settings
from app.services.risk_overrides import RiskOverrideService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models import Base
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _tenant(db, tenant_id="exit-rt"):
    from app.models import Tenant
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()
    return tenant_id


def _entitlement(db, tenant_id):
    from app.models import TenantEntitlement
    row = TenantEntitlement(tenant_id=tenant_id)
    db.add(row)
    row.plan_code = "TRADER"
    row.status = "ACTIVE"
    row.live_execution_allowed = True
    row.features_json = "[]"
    db.commit()


def _profile(db, tenant_id):
    from cryptography.fernet import Fernet
    from app.models import Mt5Profile
    key = Fernet.generate_key().decode()
    profile = Mt5Profile(
        tenant_id=tenant_id, owner_id=tenant_id, label="P", login=1,
        password_encrypted=Fernet(key.encode()).encrypt(b"pw").decode(),
        server="D", verified_trade_mode=0, verified_login=1, verified_server="D",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile, key


def test_exit_plan_override_applies_to_profile():
    db, _ = _db()
    tenant_id = _tenant(db)
    _entitlement(db, tenant_id)
    profile, key = _profile(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, profile.id, {"exit_plan_json": {"break_even_r": 1.5, "trailing_mode": "atr"}})

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": key, "break_even_r": 1.0, "trailing_mode": "r"})
    before = settings.break_even_r
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, profile.id, scope)
    assert preview_settings.break_even_r == 1.5
    assert preview_settings.trailing_mode == "atr"
    assert settings.break_even_r == before
    db.close()


def test_exit_plan_validation_rejects_bad_value():
    svc = RiskOverrideService()
    try:
        svc._validate({"exit_plan_json": {"break_even_r": 0}})
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    try:
        svc._validate({"exit_plan_json": {"trailing_mode": "foo"}})
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_exit_plan_tenant_default_inherits():
    db, _ = _db()
    tenant_id = _tenant(db)
    _entitlement(db, tenant_id)
    profile, key = _profile(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id)
    svc = RiskOverrideService()
    svc.update_tenant_risk_defaults(db, scope, {"exit_plan_json": {"partial_target_r": 3.0}})

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": key, "partial_target_r": 2.0})
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, profile.id, scope)
    assert preview_settings.partial_target_r == 3.0
    db.close()
