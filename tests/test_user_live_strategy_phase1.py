"""User live strategy Phase 1: plan gate and schema.

See docs/USER_STRATEGY_ON_MT5_PLAN.md. Decisions taken before this build:

1. Reuse the existing ``exec.live`` feature code.
2. No minimum paper scorecard gate for activation now.
3. Store ``live_enabled_at`` and ``live_disabled_reason`` on the config row
   (audit events still carry the full history).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, Mt5Profile, StrategyConfig, Tenant, TenantEntitlement
from app.services.entitlements import (
    PlanRequired,
    SubscriptionInactive,
    require_user_live_strategy,
)
from app.services.rls_manifest import RLS_TENANT_TABLES
from app.services.tenancy import TenantScope

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "20261230_000080_manual_signal_optin"
HEAD_REVISION = "20261231_000081_user_live_strategy"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _tenant(db, tenant_id: str) -> Tenant:
    tenant = Tenant(id=tenant_id, name=tenant_id, status="ACTIVE")
    db.add(tenant)
    db.commit()
    return tenant


def _entitlement(
    db,
    tenant_id: str,
    *,
    plan_code: str = "TRADER",
    status: str = "ACTIVE",
    live_allowed: bool = True,
    features: list[str] | None = None,
) -> TenantEntitlement:
    _tenant(db, tenant_id)
    row = TenantEntitlement(
        tenant_id=tenant_id,
        plan_code=plan_code,
        status=status,
        live_execution_allowed=live_allowed,
        features_json=json.dumps(features if features is not None else ["exec.live"]),
    )
    db.add(row)
    db.commit()
    return row


def _profile(db, tenant_id: str, label: str) -> Mt5Profile:
    row = Mt5Profile(
        tenant_id=tenant_id,
        owner_id="owner",
        label=label,
        login=100,
        password_encrypted="x",
        server="demo",
    )
    db.add(row)
    db.commit()
    return row


def _config(
    db,
    tenant_id: str,
    *,
    name: str,
    track: str = "user_live",
    status: str = "active",
    profile_id: int | None = None,
) -> StrategyConfig:
    row = StrategyConfig(
        tenant_id=tenant_id,
        name=name,
        track=track,
        status=status,
        strategy_names='["breakout"]',
        parameters_json="{}",
        mt5_profile_id=profile_id,
    )
    db.add(row)
    db.commit()
    return row


def test_paid_plans_pass_the_user_live_gate(db):
    for plan in ("TRADER", "DESK", "ENTERPRISE"):
        _entitlement(db, f"tenant-{plan.lower()}", plan_code=plan)
        entitlement = require_user_live_strategy(
            db, TenantScope(tenant_id=f"tenant-{plan.lower()}")
        )
        assert entitlement.plan_code == plan


def test_free_plan_is_refused_by_the_user_live_gate(db):
    _entitlement(
        db,
        "tenant-free",
        plan_code="PAPER",
        live_allowed=False,
        features=["exec.paper"],
    )
    with pytest.raises(PlanRequired) as raised:
        require_user_live_strategy(db, TenantScope(tenant_id="tenant-free"))
    assert raised.value.feature == "exec.live"
    assert raised.value.required_plans == ["TRADER", "DESK", "ENTERPRISE"]


def test_missing_entitlement_row_is_refused_fail_closed(db):
    _tenant(db, "tenant-local")
    with pytest.raises(PlanRequired):
        require_user_live_strategy(db, TenantScope(tenant_id="tenant-local"))


def test_inactive_subscription_is_refused(db):
    _entitlement(db, "tenant-expired", status="PAST_DUE")
    with pytest.raises(SubscriptionInactive) as raised:
        require_user_live_strategy(db, TenantScope(tenant_id="tenant-expired"))
    assert raised.value.status == "PAST_DUE"


def test_live_allowed_and_feature_code_must_both_pass(db):
    _entitlement(db, "tenant-no-flag", live_allowed=False)
    with pytest.raises(PlanRequired):
        require_user_live_strategy(db, TenantScope(tenant_id="tenant-no-flag"))

    _entitlement(db, "tenant-no-feature", live_allowed=True, features=["exec.paper"])
    with pytest.raises(PlanRequired):
        require_user_live_strategy(db, TenantScope(tenant_id="tenant-no-feature"))


def test_schema_has_user_live_columns_and_index(db):
    columns = set(StrategyConfig.__table__.columns.keys())
    assert {"mt5_profile_id", "live_enabled_at", "live_disabled_reason"} <= columns
    indexes = {index.name for index in StrategyConfig.__table__.indexes}
    assert "uq_strategy_configs_one_active_user_live_per_profile" in indexes
    assert "strategy_configs" in RLS_TENANT_TABLES


def test_one_active_user_live_config_per_profile(db):
    _tenant(db, "tenant-a")
    _tenant(db, "tenant-b")
    profile_one = _profile(db, "tenant-a", "Profile one")
    profile_two = _profile(db, "tenant-a", "Profile two")
    other_tenant_profile = _profile(db, "tenant-b", "Other tenant")

    _config(db, "tenant-a", name="Live one", profile_id=profile_one.id)
    # A second active user live config on the same profile is rejected.
    with pytest.raises(IntegrityError):
        _config(db, "tenant-a", name="Live two", profile_id=profile_one.id)
    db.rollback()

    # An inactive second config on the same profile is allowed.
    _config(db, "tenant-a", name="Live two", status="inactive", profile_id=profile_one.id)
    # Another profile can have its own active user live config.
    _config(db, "tenant-a", name="Live three", profile_id=profile_two.id)
    # Another tenant's profile is separate.
    _config(db, "tenant-b", name="Live four", profile_id=other_tenant_profile.id)

    active = (
        db.query(StrategyConfig)
        .filter_by(track="user_live", status="active", mt5_profile_id=profile_one.id)
        .all()
    )
    assert [row.name for row in active] == ["Live one"]


def test_user_live_track_is_allowed_and_bad_tracks_are_refused(db):
    _tenant(db, "tenant-check")
    _config(db, "tenant-check", name="Allowed live", profile_id=None)
    with pytest.raises(IntegrityError):
        _config(db, "tenant-check", name="Bad track", track="live_user")
    db.rollback()


def test_migration_upgrade_and_downgrade_on_sqlite(tmp_path: Path):
    db_path = tmp_path / "beacon_user_live.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, PREVIOUS_REVISION)
    command.upgrade(config, HEAD_REVISION)

    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("strategy_configs")}
    assert {"mt5_profile_id", "live_enabled_at", "live_disabled_reason"} <= columns
    indexes = {index["name"] for index in inspector.get_indexes("strategy_configs")}
    assert "uq_strategy_configs_one_active_user_live_per_profile" in indexes

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('mig-live', 'Mig Live', 'PERSONAL', 'ACTIVE', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO strategy_configs "
                "(tenant_id, name, track, status, strategy_names, parameters_json, version, "
                "created_at, updated_at) VALUES "
                "('mig-live', 'My live', 'user_live', 'active', '[\"breakout\"]', '{}', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        version = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    assert version == HEAD_REVISION

    command.downgrade(config, PREVIOUS_REVISION)
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("strategy_configs")}
    assert "mt5_profile_id" not in columns
    assert "live_enabled_at" not in columns
    assert "live_disabled_reason" not in columns
    indexes = {index["name"] for index in inspector.get_indexes("strategy_configs")}
    assert "uq_strategy_configs_one_active_user_live_per_profile" not in indexes
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT COUNT(*) FROM strategy_configs")).scalar_one()
        version = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    assert rows == 0
    assert version == PREVIOUS_REVISION
    engine.dispose()
