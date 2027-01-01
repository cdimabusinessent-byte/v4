"""User live strategy Phase 2: service methods (docs/USER_STRATEGY_ON_MT5_PLAN.md)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.models import Base, Mt5Profile, StrategyConfig, Tenant, TenantAuditEvent, TenantEntitlement
from app.services.entitlements import PlanRequired, SubscriptionInactive
from app.services.strategy_configs import StrategyConfigError, StrategyConfigService
from app.services.tenancy import TenantScope

TENANT_ID = "live-tenant"
OTHER_TENANT_ID = "other-tenant"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Tenant(id=TENANT_ID, name="Live Tenant", status="ACTIVE"))
    session.add(Tenant(id=OTHER_TENANT_ID, name="Other Tenant", status="ACTIVE"))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def scope() -> TenantScope:
    return TenantScope(tenant_id=TENANT_ID, actor_user_id=1, role="OWNER")


@pytest.fixture()
def service() -> StrategyConfigService:
    return StrategyConfigService(get_settings())


def _entitlement(
    db,
    tenant_id: str = TENANT_ID,
    *,
    plan_code: str = "TRADER",
    status: str = "ACTIVE",
    live_allowed: bool = True,
    features: list[str] | None = None,
) -> TenantEntitlement:
    row = db.get(TenantEntitlement, tenant_id)
    if row is None:
        row = TenantEntitlement(tenant_id=tenant_id)
        db.add(row)
    row.plan_code = plan_code
    row.status = status
    row.live_execution_allowed = live_allowed
    row.features_json = json.dumps(features if features is not None else ["exec.live"])
    db.commit()
    return row


def _profile(
    db,
    tenant_id: str = TENANT_ID,
    *,
    label: str = "Verified profile",
    login: int = 424242,
    server: str = "Demo-Server",
    verified: bool = True,
    connection_ok: bool = True,
) -> Mt5Profile:
    profile = Mt5Profile(
        tenant_id=tenant_id,
        owner_id=tenant_id,
        label=label,
        login=login,
        password_encrypted="x",
        server=server,
        verified_trade_mode=0 if verified else None,
        verified_login=login if verified else None,
        verified_server=server if verified else None,
        last_connection_ok=connection_ok,
    )
    db.add(profile)
    db.commit()
    return profile


def _audit_actions(db, config_id: int) -> list[str]:
    rows = db.scalars(
        select(TenantAuditEvent)
        .where(
            TenantAuditEvent.tenant_id == TENANT_ID,
            TenantAuditEvent.resource_type == "STRATEGY_CONFIG",
            TenantAuditEvent.resource_id == str(config_id),
        )
        .order_by(TenantAuditEvent.id.asc())
    ).all()
    return [row.action for row in rows]


def test_create_requires_the_plan_gate(db, scope, service):
    _entitlement(db, plan_code="PAPER", live_allowed=False, features=["exec.paper"])
    with pytest.raises(PlanRequired):
        service.create_user_live_config(
            db, scope, name="Live free", strategy_names=["breakout"]
        )


def test_create_requires_an_active_subscription(db, scope, service):
    _entitlement(db, status="PAST_DUE")
    with pytest.raises(SubscriptionInactive):
        service.create_user_live_config(
            db, scope, name="Live expired", strategy_names=["breakout"]
        )


def test_create_saves_an_inactive_user_live_config_with_one_strategy(db, scope, service):
    _entitlement(db)
    created = service.create_user_live_config(
        db, scope, name="My live breakout", strategy_names=["breakout"], parameters={}
    )
    assert created["track"] == "user_live"
    assert created["status"] == "inactive"
    assert created["locked"] is False
    assert created["simulated"] is False
    assert created["mt5_profile_id"] is None
    assert created["live_enabled_at"] is None
    assert "disclaimer" not in created
    assert _audit_actions(db, created["id"]) == ["STRATEGY_CONFIG_CREATED"]

    with pytest.raises(StrategyConfigError, match="exactly one strategy"):
        service.create_user_live_config(
            db, scope, name="Two live", strategy_names=["breakout", "momentum"]
        )
    with pytest.raises(StrategyConfigError, match="Unknown strategy"):
        service.create_user_live_config(
            db, scope, name="Bad live", strategy_names=["not-a-strategy"]
        )
    with pytest.raises(StrategyConfigError, match="already exists"):
        service.create_user_live_config(
            db, scope, name="My live breakout", strategy_names=["breakout"]
        )


def test_update_requires_plan_gate_and_bumps_version(db, scope, service):
    _entitlement(db)
    created = service.create_user_live_config(
        db, scope, name="Live edit", strategy_names=["breakout"]
    )
    updated = service.update_user_live_config(
        db,
        scope,
        created["id"],
        name="Live edited",
        strategy_names=["momentum"],
        parameters={"momentum": {}},
    )
    assert updated["name"] == "Live edited"
    assert updated["strategy_names"] == ["momentum"]
    assert updated["version"] == 2
    assert _audit_actions(db, created["id"]) == [
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_UPDATED",
    ]

    _entitlement(db, plan_code="PAPER", live_allowed=False, features=["exec.paper"])
    with pytest.raises(PlanRequired):
        service.update_user_live_config(db, scope, created["id"], name="No plan")


def test_update_refuses_other_tracks(db, scope, service):
    _entitlement(db)
    default = service.ensure_beacon_default(db, scope)
    paper = service.create_user_paper_config(
        db, scope, name="Paper config", strategy_names=["breakout"]
    )
    with pytest.raises(StrategyConfigError, match="locked"):
        service.update_user_live_config(db, scope, default["id"], name="Rename default")
    with pytest.raises(StrategyConfigError, match="not a user live config"):
        service.update_user_live_config(db, scope, paper["id"], name="Rename paper")


def test_activate_requires_the_plan_gate(db, scope, service):
    _entitlement(db)
    profile = _profile(db)
    created = service.create_user_live_config(
        db, scope, name="Live gated", strategy_names=["breakout"]
    )
    _entitlement(db, status="SUSPENDED")
    with pytest.raises(SubscriptionInactive):
        service.activate_user_live_config(db, scope, created["id"], profile.id)


def test_activate_refuses_a_profile_from_another_tenant(db, scope, service):
    _entitlement(db)
    _entitlement(db, OTHER_TENANT_ID)
    foreign = _profile(db, OTHER_TENANT_ID)
    created = service.create_user_live_config(
        db, scope, name="Live foreign", strategy_names=["breakout"]
    )
    with pytest.raises(StrategyConfigError, match="not found for this tenant"):
        service.activate_user_live_config(db, scope, created["id"], foreign.id)


def test_activate_requires_a_verified_profile(db, scope, service):
    _entitlement(db)
    created = service.create_user_live_config(
        db, scope, name="Live verify", strategy_names=["breakout"]
    )

    unverified = _profile(db, label="Unverified", verified=False)
    with pytest.raises(StrategyConfigError, match="not verified"):
        service.activate_user_live_config(db, scope, created["id"], unverified.id)

    stale_connection = _profile(db, label="Stale", connection_ok=False)
    with pytest.raises(StrategyConfigError, match="not verified"):
        service.activate_user_live_config(db, scope, created["id"], stale_connection.id)

    mismatch = _profile(db, label="Mismatch")
    mismatch.server = "Other-Server"
    db.add(mismatch)
    db.commit()
    with pytest.raises(StrategyConfigError, match="not verified"):
        service.activate_user_live_config(db, scope, created["id"], mismatch.id)


def test_activate_binds_profile_and_writes_audit(db, scope, service):
    _entitlement(db)
    profile = _profile(db)
    created = service.create_user_live_config(
        db, scope, name="Live active", strategy_names=["breakout"]
    )
    activated = service.activate_user_live_config(db, scope, created["id"], profile.id)
    assert activated["status"] == "active"
    assert activated["mt5_profile_id"] == profile.id
    assert activated["live_enabled_at"] is not None
    assert activated["live_disabled_reason"] is None
    assert _audit_actions(db, created["id"]) == [
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_ACTIVATED",
    ]
    row = db.scalar(
        select(StrategyConfig).where(StrategyConfig.id == created["id"])
    )
    assert row.mt5_profile_id == profile.id
    assert row.live_enabled_at is not None
    assert service.get_active_user_live_config(db, scope, profile.id).id == created["id"]

    # Activating the same config on the same profile again is a no-op.
    again = service.activate_user_live_config(db, scope, created["id"], profile.id)
    assert again["status"] == "active"
    assert _audit_actions(db, created["id"]) == [
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_ACTIVATED",
    ]


def test_one_active_user_live_config_per_profile(db, scope, service):
    _entitlement(db)
    profile_one = _profile(db, label="Profile one")
    profile_two = _profile(db, label="Profile two")
    first = service.create_user_live_config(
        db, scope, name="Live first", strategy_names=["breakout"]
    )
    second = service.create_user_live_config(
        db, scope, name="Live second", strategy_names=["momentum"]
    )
    service.activate_user_live_config(db, scope, first["id"], profile_one.id)

    with pytest.raises(StrategyConfigError, match="already runs an active user live"):
        service.activate_user_live_config(db, scope, second["id"], profile_one.id)

    # Another profile can run its own active user live config.
    other = service.activate_user_live_config(db, scope, second["id"], profile_two.id)
    assert other["status"] == "active"
    assert other["mt5_profile_id"] == profile_two.id

    # After deactivation the profile can run another config.
    deactivated = service.deactivate_user_live_config(
        db, scope, first["id"], reason="Switch strategy"
    )
    assert deactivated["status"] == "inactive"
    assert deactivated["live_disabled_reason"] == "Switch strategy"
    third = service.create_user_live_config(
        db, scope, name="Live third", strategy_names=["mean-reversion"]
    )
    activated = service.activate_user_live_config(db, scope, third["id"], profile_one.id)
    assert activated["status"] == "active"
    assert service.get_active_user_live_config(db, scope, profile_one.id).id == third["id"]
    assert _audit_actions(db, first["id"]) == [
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_ACTIVATED",
        "STRATEGY_CONFIG_DEACTIVATED",
    ]


def test_deactivate_still_works_after_a_plan_downgrade(db, scope, service):
    _entitlement(db)
    profile = _profile(db)
    created = service.create_user_live_config(
        db, scope, name="Live downgrade", strategy_names=["breakout"]
    )
    service.activate_user_live_config(db, scope, created["id"], profile.id)

    # Downgrade to the free plan: writes are refused, but turning live off works.
    _entitlement(db, plan_code="PAPER", live_allowed=False, features=["exec.paper"])
    with pytest.raises(PlanRequired):
        service.activate_user_live_config(db, scope, created["id"], profile.id)
    off = service.deactivate_user_live_config(db, scope, created["id"])
    assert off["status"] == "inactive"

    # An inactive config deactivates as a no-op with no extra audit event.
    again = service.deactivate_user_live_config(db, scope, created["id"], reason="Again")
    assert again["status"] == "inactive"
    assert _audit_actions(db, created["id"])[-1] == "STRATEGY_CONFIG_DEACTIVATED"
    assert len(_audit_actions(db, created["id"])) == 3


def test_deactivate_refuses_other_tracks_and_foreign_tenant(db, scope, service):
    _entitlement(db)
    _entitlement(db, OTHER_TENANT_ID)
    default = service.ensure_beacon_default(db, scope)
    profile = _profile(db)
    created = service.create_user_live_config(
        db, scope, name="Live tenant", strategy_names=["breakout"]
    )
    service.activate_user_live_config(db, scope, created["id"], profile.id)

    with pytest.raises(StrategyConfigError, match="locked"):
        service.deactivate_user_live_config(db, scope, default["id"])

    other_scope = TenantScope(tenant_id=OTHER_TENANT_ID, actor_user_id=2, role="OWNER")
    with pytest.raises(StrategyConfigError, match="not found"):
        service.deactivate_user_live_config(db, other_scope, created["id"])
