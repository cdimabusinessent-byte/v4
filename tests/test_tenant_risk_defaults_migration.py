"""Migration test for tenant-level risk defaults (000084)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PREVIOUS_REVISION = "20270102_000083_advanced_trader_risk_overrides"
HEAD_REVISION = "20270103_000084_tenant_risk_defaults"


def test_migration_000084_upgrade_and_downgrade_on_sqlite(tmp_path: Path):
    db_path = tmp_path / "beacon_tenant_defaults.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, PREVIOUS_REVISION)
    command.upgrade(config, HEAD_REVISION)

    inspector = inspect(engine)
    assert "tenant_risk_defaults" in set(inspector.get_table_names())
    columns = {c["name"] for c in inspector.get_columns("tenant_risk_defaults")}
    assert "risk_daily_loss_limit_pct" in columns
    assert "exit_plan_json" in columns
    assert "tenant_id" in columns

    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == HEAD_REVISION

    command.downgrade(config, PREVIOUS_REVISION)
    inspector = inspect(engine)
    assert "tenant_risk_defaults" not in set(inspector.get_table_names())
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == PREVIOUS_REVISION
    engine.dispose()