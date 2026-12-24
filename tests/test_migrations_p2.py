"""P2 migration up/down and legacy backfill regression tests."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, text

from alembic import command

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _config(db_path: Path) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return config


def test_p2_migration_backfill_repair_and_sqlite_downgrade(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_p2_migrations.db"
    config = _config(db_path)

    # Build the schema through migration 20, then seed legacy halt rows.
    command.upgrade(config, "20261202_000020_tenant_evidence_and_keys")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT OR IGNORE INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('local', 'Local Operator', 'PERSONAL', 'ACTIVE', datetime('now'), datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO risk_control_state "
                "(scope, tenant_id, emergency_stop_enabled, reason, changed_by, activated_at, changed_at) "
                "VALUES ('global', 'local', 1, 'legacy global halt', 'legacy', datetime('now'), datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO risk_control_state "
                "(scope, tenant_id, emergency_stop_enabled, reason, changed_by, activated_at, changed_at) "
                "VALUES ('platform', 'local', 0, 'legacy platform halt', 'legacy', NULL, datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO risk_control_events "
                "(tenant_id, scope, control_name, previous_enabled, enabled, reason, changed_by, created_at) "
                "VALUES ('local', 'global', 'EMERGENCY_ENTRY_HALT', 0, 1, 'legacy', 'legacy', datetime('now'))"
            )
        )

    # Migration 21 must assign legacy global rows to local, platform rows to platform.
    command.upgrade(config, "20261202_000021_tenant_backfill_and_enforce")
    with engine.connect() as connection:
        local_state = connection.execute(
            text("SELECT tenant_id, scope FROM risk_control_state WHERE reason = 'legacy global halt'")
        ).one()
        platform_state = connection.execute(
            text("SELECT tenant_id, scope FROM risk_control_state WHERE reason = 'legacy platform halt'")
        ).one()
        event = connection.execute(
            text("SELECT tenant_id, scope FROM risk_control_events WHERE control_name = 'EMERGENCY_ENTRY_HALT'")
        ).one()
    assert tuple(local_state) == ("local", "tenant:local:emergency_entry_halt")
    assert tuple(platform_state) == ("platform", "platform:emergency_entry_halt")
    assert tuple(event) == ("local", "tenant:local:emergency_entry_halt")

    # Simulate a database that ran the old migration 21, then apply repair 23.
    command.upgrade(config, "20261202_000022_execution_cost_tenant")
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE risk_control_state SET tenant_id = 'platform' "
                "WHERE scope = 'tenant:local:emergency_entry_halt'"
            )
        )
    command.upgrade(config, "head")
    with engine.connect() as connection:
        repaired = connection.execute(
            text(
                "SELECT tenant_id FROM risk_control_state "
                "WHERE scope = 'tenant:local:emergency_entry_halt'"
            )
        ).scalar_one()
    assert repaired == "local"

    # The full SQLite downgrade path through migration 22 and its batched
    # constraint swaps must be reversible.
    command.downgrade(config, "20261202_000018")
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        evidence_columns = {
            row[1] for row in connection.execute(text("PRAGMA table_info(deployment_evidence)"))
        }
    assert version == "20261202_000018"
    assert "tenant_id" not in evidence_columns


def test_repair_migration_replaces_legacy_sqlite_cost_constraint(tmp_path: Path) -> None:
    """Databases that ran the old SQLite upgrade get the tenant-qualified key."""
    from sqlalchemy import inspect

    db_path = tmp_path / "beacon_legacy_cost_constraint.db"
    config = _config(db_path)
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(255) NOT NULL)"))
        connection.execute(
            text(
                "INSERT INTO alembic_version (version_num) "
                "VALUES ('20261202_000022_execution_cost_tenant')"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE execution_cost_profiles ("
                "id INTEGER NOT NULL PRIMARY KEY, "
                "tenant_id VARCHAR(36) NOT NULL, "
                "provider VARCHAR(20) NOT NULL, "
                "execution_symbol VARCHAR(32) NOT NULL, "
                "session_label VARCHAR(20) NOT NULL, "
                "sample_size INTEGER NOT NULL, "
                "median_spread_bps FLOAT NOT NULL, "
                "median_slippage_bps FLOAT NOT NULL, "
                "median_fee_bps FLOAT NOT NULL, "
                "observed_from DATETIME NOT NULL, "
                "observed_to DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL, "
                "CONSTRAINT uq_execution_cost_profile_scope "
                "UNIQUE (provider, execution_symbol, session_label))"
            )
        )

    command.upgrade(config, "20261202_000023")
    constraints = inspect(engine).get_unique_constraints("execution_cost_profiles")
    assert {
        tuple(item["column_names"]) for item in constraints
    } == {("tenant_id", "provider", "execution_symbol", "session_label")}

