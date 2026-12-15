"""Strategy config schema (TODO item 14, Steps 3-4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import (
    Base,
    ExecutionRequest,
    Mt5Profile,
    StrategyConfig,
    Tenant,
    Trade,
)
from app.services.rls_manifest import RLS_TENANT_TABLES

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "20261214_000033_global_tables_rls"
HEAD_REVISION = "20261215_000038_mt5_profile_verified_account"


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


def _config(db, tenant_id: str, *, name: str, track: str, status: str = "active") -> StrategyConfig:
    row = StrategyConfig(tenant_id=tenant_id, name=name, track=track, status=status)
    db.add(row)
    db.commit()
    return row


def test_schema_columns_exist_on_related_models(db):
    assert "strategy_config_id" in Mt5Profile.__table__.columns
    assert "strategy_config_id" in Trade.__table__.columns
    assert "strategy_config_id" in ExecutionRequest.__table__.columns
    assert StrategyConfig.__table__.c.track is not None
    assert StrategyConfig.__table__.c.status is not None


def test_one_active_beacon_default_per_tenant_and_one_active_user_paper_per_tenant(db):
    _tenant(db, "tenant-a")
    _tenant(db, "tenant-b")

    _config(db, "tenant-a", name="Beacon default", track="beacon_default")
    # A second active Beacon default for the same tenant is rejected.
    with pytest.raises(IntegrityError):
        _config(db, "tenant-a", name="Beacon default 2", track="beacon_default")
    db.rollback()

    # An inactive second Beacon default is allowed.
    _config(db, "tenant-a", name="Beacon default 2", track="beacon_default", status="inactive")

    # A second active user paper config for the same tenant is rejected.
    _config(db, "tenant-a", name="My RSI", track="user_paper")
    with pytest.raises(IntegrityError):
        _config(db, "tenant-a", name="My breakout", track="user_paper")
    db.rollback()
    # Many saved user paper configs are allowed when only one is active.
    _config(db, "tenant-a", name="My breakout", track="user_paper", status="inactive")

    # Another tenant has its own active Beacon default.
    _config(db, "tenant-b", name="Beacon default", track="beacon_default")

    rows = db.query(StrategyConfig).filter_by(tenant_id="tenant-a", track="beacon_default", status="active").all()
    assert len(rows) == 1
    paper_rows = db.query(StrategyConfig).filter_by(tenant_id="tenant-a", track="user_paper", status="active").all()
    assert [row.name for row in paper_rows] == ["My RSI"]


def test_track_and_status_are_checked(db):
    _tenant(db, "tenant-check")
    with pytest.raises(IntegrityError):
        _config(db, "tenant-check", name="Bad track", track="live_user")
    db.rollback()
    with pytest.raises(IntegrityError):
        _config(db, "tenant-check", name="Bad status", track="user_paper", status="paused")
    db.rollback()


def test_strategy_config_tables_are_in_rls_manifest():
    assert "strategy_configs" in RLS_TENANT_TABLES
    assert "paper_accounts" in RLS_TENANT_TABLES
    assert "paper_ledger_entries" in RLS_TENANT_TABLES
    assert "tenant_strategy_scorecards" in RLS_TENANT_TABLES


def test_migrations_upgrade_and_downgrade_on_sqlite(tmp_path: Path):
    db_path = tmp_path / "beacon_strategy_config.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, PREVIOUS_REVISION)
    command.upgrade(config, HEAD_REVISION)

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"strategy_configs", "paper_accounts", "paper_ledger_entries"} <= tables
    for table in ("mt5_profiles", "trades", "execution_requests"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert "strategy_config_id" in columns, table
    indexes = {index["name"] for index in inspector.get_indexes("strategy_configs")}
    assert "uq_strategy_configs_one_active_beacon_default_per_tenant" in indexes
    assert "uq_strategy_configs_one_active_user_paper_per_tenant" in indexes

    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION

    command.downgrade(config, PREVIOUS_REVISION)

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert "strategy_configs" not in tables
    assert "paper_accounts" not in tables
    assert "paper_ledger_entries" not in tables
    for table in ("mt5_profiles", "trades", "execution_requests"):
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert "strategy_config_id" not in columns, table
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == PREVIOUS_REVISION
    engine.dispose()
