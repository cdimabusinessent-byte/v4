"""Advanced trader customization Phase 2: risk override service."""

from __future__ import annotations

from copy import deepcopy

from app.config import get_settings
from app.models import Mt5Profile, Tenant
from app.services.entitlements import PlanRequired, SubscriptionInactive
from app.services.risk_overrides import RiskOverrideService
from app.services.tenancy import TenantScope

TENANT_ID = "adv-phase2"
OTHER_TENANT_ID = "adv-phase2-other"


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models import Base

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _tenant(db, tenant_id=TENANT_ID):
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()


def _entitlement(db, tenant_id=TENANT_ID, plan_code="TRADER", status="ACTIVE"):
    from app.models import TenantEntitlement

    row = db.get(TenantEntitlement, tenant_id)
    if row is None:
        row = TenantEntitlement(tenant_id=tenant_id)
        db.add(row)
    row.plan_code = plan_code
    row.status = status
    row.live_execution_allowed = True
    row.features_json = "[]"
    db.commit()


def _profile(db, tenant_id=TENANT_ID, label="P"):
    profile = Mt5Profile(
        tenant_id=tenant_id,
        owner_id=tenant_id,
        label=label,
        login=1,
        password_encrypted="x",
        server="D",
        verified_trade_mode=0,
        verified_login=1,
        verified_server="D",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile


def test_override_affects_only_selected_profile():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p1 = _profile(db, label="P1")
    p2 = _profile(db, label="P2")
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p1.id, {"risk_daily_loss_limit_pct": 1.2})
    assert svc.get_profile_override(db, scope, p1.id)["risk_daily_loss_limit_pct"] == 1.2
    assert svc.get_profile_override(db, scope, p2.id) is None
    db.close()


def test_cross_tenant_update_fails():
    db, _ = _db()
    _tenant(db, TENANT_ID)
    _tenant(db, OTHER_TENANT_ID)
    _entitlement(db, TENANT_ID)
    _entitlement(db, OTHER_TENANT_ID)
    p = _profile(db, TENANT_ID)
    other_scope = TenantScope(tenant_id=OTHER_TENANT_ID)
    svc = RiskOverrideService()
    try:
        svc.update_profile_overrides(db, other_scope, p.id, {"risk_daily_loss_limit_pct": 1.0})
        raise AssertionError("cross-tenant update passed")
    except ValueError:
        pass
    db.close()


def test_bounds_validation_rejects_bad_values():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    for bad in ({"risk_daily_loss_limit_pct": -1}, {"risk_daily_loss_limit_pct": 101}, {"risk_daily_loss_limit_pct": "x"}):
        try:
            svc.update_profile_overrides(db, scope, p.id, bad)
            raise AssertionError("bad value accepted")
        except (ValueError, TypeError):
            pass
    # over platform cap
    try:
        svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 999})
        raise AssertionError("over-cap value accepted")
    except ValueError:
        pass
    db.close()


def test_downgrade_disables_writes_and_runtime_ignores_overrides():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 1.2})
    # downgrade
    from app.models import TenantEntitlement

    ent = db.get(TenantEntitlement, TENANT_ID)
    ent.status = "PAST_DUE"
    db.commit()
    try:
        svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 0.5})
        raise AssertionError("write after downgrade passed")
    except SubscriptionInactive:
        pass
    svc.downgrade_tenant(db, scope)
    assert svc.get_profile_override(db, scope, p.id) is None
    base = get_settings()
    before = base.risk_daily_loss_limit_pct
    effective = svc.get_effective_risk_settings(db, scope, p.id, base)
    assert effective.risk_daily_loss_limit_pct == before
    assert base.risk_daily_loss_limit_pct == before
    db.close()


def test_base_settings_not_mutated():
    db, _ = _db()
    _tenant(db)
    _entitlement(db)
    p = _profile(db)
    scope = TenantScope(tenant_id=TENANT_ID)
    svc = RiskOverrideService()
    svc.update_profile_overrides(db, scope, p.id, {"risk_daily_loss_limit_pct": 0.5})
    base = get_settings()
    before = base.risk_daily_loss_limit_pct
    effective = svc.get_effective_risk_settings(db, scope, p.id, base)
    assert effective.risk_daily_loss_limit_pct == 0.5
    assert base.risk_daily_loss_limit_pct == before
    db.close()
