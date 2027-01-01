"""Runtime overlay tests for advanced risk overrides."""

from __future__ import annotations

from cryptography.fernet import Fernet

from copy import deepcopy

from app.config import get_settings
from app.models import Mt5Profile, Tenant
from app.services.mt5_profiles import Mt5ProfileService
from app.services.risk_overrides import RiskOverrideService
from app.services.tenancy import TenantScope

TENANT_ID = "risk-runtime"
_TEST_KEY = Fernet.generate_key().decode()


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models import Base

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _tenant(db):
    db.add(Tenant(id=TENANT_ID, name=TENANT_ID, status="ACTIVE"))
    db.commit()


def _entitlement(db):
    from app.models import TenantEntitlement

    row = TenantEntitlement(tenant_id=TENANT_ID)
    db.add(row)
    row.plan_code = "TRADER"
    row.status = "ACTIVE"
    row.live_execution_allowed = True
    row.features_json = "[]"
    db.commit()


def _profile(db, label="P"):
    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label=label,
        login=1,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server="D",
        verified_trade_mode=0,
        verified_login=1,
        verified_server="D",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile


def test_preview_and_worker_apply_override_to_selected_profile_only():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p1 = _profile(db, "P1")
    p2 = _profile(db, "P2")
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p1.id, {"risk_daily_loss_limit_pct": 0.7})

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": _TEST_KEY})
    before = settings.risk_daily_loss_limit_pct
    ms = Mt5ProfileService(settings)

    preview_settings, _ = ms.build_preview_settings_from_profile(db, p1.id, scope)
    worker_settings = ms.build_worker_settings(db, p1.id, scope)
    assert preview_settings.risk_daily_loss_limit_pct == 0.7
    assert worker_settings.risk_daily_loss_limit_pct == 0.7

    preview_other, _ = ms.build_preview_settings_from_profile(db, p2.id, scope)
    assert preview_other.risk_daily_loss_limit_pct == before

    # Base settings not mutated.
    assert settings.risk_daily_loss_limit_pct == before
    db.close()


def test_downgrade_ignores_overrides_at_runtime():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 0.4})

    from app.models import TenantEntitlement

    ent = db.get(TenantEntitlement, TENANT_ID)
    ent.status = "PAST_DUE"
    db.commit()
    svc.downgrade_tenant(db, scope)

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": _TEST_KEY})
    before = settings.risk_daily_loss_limit_pct
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, p.id, scope)
    assert preview_settings.risk_daily_loss_limit_pct == before
    db.close()


def test_clearing_field_restores_inheritance():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 0.4})
    assert svc.get_profile_override(db, scope, p.id)["risk_daily_loss_limit_pct"] == 0.4

    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": None})
    override = svc.get_profile_override(db, scope, p.id)
    assert override is not None
    assert override["risk_daily_loss_limit_pct"] is None

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": _TEST_KEY})
    before = settings.risk_daily_loss_limit_pct
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, p.id, scope)
    assert preview_settings.risk_daily_loss_limit_pct == before
    db.close()


def test_tenant_defaults_apply_and_profile_override_precedes():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_tenant_risk_defaults(db, scope, {"risk_daily_loss_limit_pct": 1.2})
    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 0.9})

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": _TEST_KEY})
    before = settings.risk_daily_loss_limit_pct
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, p.id, scope)
    assert preview_settings.risk_daily_loss_limit_pct == 0.9

    # Profile without override inherits tenant default.
    p2 = _profile(db, "P2")
    preview2, _ = ms.build_preview_settings_from_profile(db, p2.id, scope)
    assert preview2.risk_daily_loss_limit_pct == 1.2
    assert settings.risk_daily_loss_limit_pct == before
    db.close()


def test_tenant_defaults_downgrade_ignored():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_tenant_risk_defaults(db, scope, {"risk_daily_loss_limit_pct": 1.2})

    from app.models import TenantEntitlement

    ent = db.get(TenantEntitlement, TENANT_ID)
    ent.status = "PAST_DUE"
    db.commit()
    svc.downgrade_tenant(db, scope)

    settings = get_settings().model_copy(update={"mt5_profile_encryption_key": _TEST_KEY})
    before = settings.risk_daily_loss_limit_pct
    ms = Mt5ProfileService(settings)
    preview_settings, _ = ms.build_preview_settings_from_profile(db, p.id, scope)
    assert preview_settings.risk_daily_loss_limit_pct == before
    db.close()
