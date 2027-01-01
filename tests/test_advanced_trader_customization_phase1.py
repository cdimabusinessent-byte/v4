"""Advanced trader customization Phase 1: plan gate, schema, migration."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.models import Mt5ProfileRiskOverride, Tenant, TenantEntitlement
from app.services.entitlements import (
    PlanRequired,
    SubscriptionInactive,
    require_advanced_customization,
)
from app.services.tenancy import TenantScope

TENANT_ID = "adv-phase1"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREVIOUS_REVISION = "20270101_000082_user_live_scorecards"
HEAD_REVISION = "20270102_000083_advanced_trader_risk_overrides"


def _db():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False})
    from app.models import Base

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _entitlement(db, *, plan_code="TRADER", status="ACTIVE"):
    row = db.get(TenantEntitlement, TENANT_ID)
    if row is None:
        row = TenantEntitlement(tenant_id=TENANT_ID)
        db.add(row)
    row.plan_code = plan_code
    row.status = status
    row.live_execution_allowed = True
    row.features_json = "[]"
    db.commit()
    return row


def test_plan_gate_allows_paid_active_tenants():
    db, _ = _db()
    db.add(Tenant(id=TENANT_ID, name="Adv", status="ACTIVE"))
    db.commit()
    _entitlement(db, plan_code="TRADER", status="ACTIVE")
    scope = TenantScope(tenant_id=TENANT_ID)
    assert require_advanced_customization(db, scope).plan_code == "TRADER"
    db.close()


def test_plan_gate_refuses_free_and_inactive_tenants():
    db, _ = _db()
    db.add(Tenant(id=TENANT_ID, name="Adv", status="ACTIVE"))
    db.commit()
    scope = TenantScope(tenant_id=TENANT_ID)

    _entitlement(db, plan_code="PAPER", status="ACTIVE")
    try:
        require_advanced_customization(db, scope)
        raise AssertionError("free tenant passed")
    except PlanRequired:
        pass

    _entitlement(db, plan_code="TRADER", status="PAST_DUE")
    try:
        require_advanced_customization(db, scope)
        raise AssertionError("inactive tenant passed")
    except SubscriptionInactive:
        pass
    db.close()


def test_plan_gate_refuses_missing_entitlement():
    db, _ = _db()
    db.add(Tenant(id=TENANT_ID, name="Adv", status="ACTIVE"))
    db.commit()
    scope = TenantScope(tenant_id=TENANT_ID)
    try:
        require_advanced_customization(db, scope)
        raise AssertionError("missing entitlement passed")
    except PlanRequired:
        pass
    db.close()


def test_model_can_store_override_row():
    db, _ = _db()
    db.add(Tenant(id=TENANT_ID, name="Adv", status="ACTIVE"))
    db.commit()
    profile = None
    from app.models import Mt5Profile

    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label="P",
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
    row = Mt5ProfileRiskOverride(tenant_id=TENANT_ID, profile_id=profile.id, risk_daily_loss_limit_pct=1.5)
    db.add(row)
    db.commit()
    assert db.get(Mt5ProfileRiskOverride, row.id).risk_daily_loss_limit_pct == 1.5
    db.close()


def test_migration_upgrade_and_downgrade_on_sqlite(tmp_path: Path):
    db_path = tmp_path / "beacon_adv.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, PREVIOUS_REVISION)
    command.upgrade(config, HEAD_REVISION)

    inspector = inspect(engine)
    assert "mt5_profile_risk_overrides" in set(inspector.get_table_names())
    columns = {c["name"] for c in inspector.get_columns("mt5_profile_risk_overrides")}
    assert "risk_daily_loss_limit_pct" in columns
    assert "exit_plan_json" in columns

    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION

    command.downgrade(config, PREVIOUS_REVISION)
    inspector = inspect(engine)
    assert "mt5_profile_risk_overrides" not in set(inspector.get_table_names())
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == PREVIOUS_REVISION
    engine.dispose()
