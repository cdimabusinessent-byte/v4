"""PostgreSQL checks for the strategy config and paper ledger migrations.

These tests run only when RUN_POSTGRES_TESTS=1 and a test PostgreSQL URL
is set (conftest skips them otherwise, same rule as test_postgres_rls.py).

They prove, on a real PostgreSQL server:

* migrations 000034, 000035, and 000036 upgrade and downgrade cleanly;
* migration 000036 keeps only the newest active user paper config per
  tenant and its partial unique index blocks a second active row;
* strategy_configs, paper_accounts, and paper_ledger_entries have row
  level security on, a tenant policy, and tenant isolation through the
  app role.
"""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import Base, PaperAccount, PaperLedgerEntry, StrategyConfig, Tenant
from app.services.paper_ledger import PaperLedgerService
from app.services.strategy_configs import StrategyConfigService
from app.services.strategy_runtime import set_database_tenant
from app.services.tenancy import TenantScope

pytestmark = pytest.mark.postgres

def _alembic_config(url: str) -> Config:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def _migrator_url(admin_url) -> str:
    return admin_url.set(
        username="beacon_migrator", password="beacon_migrator_test_password"
    ).render_as_string(hide_password=False)


def _clear_tenant(db) -> None:
    db.execute(text("SELECT set_config('app.tenant_id', '', false)"))
    db.commit()


def test_migration_000036_dedupes_and_blocks_second_active(postgres_engine, postgres_admin_url):
    """000036 keeps the newest active paper config and blocks a second one."""
    migrator = create_engine(_migrator_url(postgres_admin_url), pool_pre_ping=True)
    try:
        config = _alembic_config(_migrator_url(postgres_admin_url))
        # Fixture setup already migrated to head. Step down to 000034 so
        # two active paper rows can exist, then run 000035 and 000036.
        command.downgrade(config, "20261215_000034_strategy_configs")
        command.upgrade(config, "20261215_000034_strategy_configs")
        with migrator.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                    "VALUES ('mig036', 'Mig036', 'PERSONAL', 'ACTIVE', now(), now())"
                )
            )
            # Two active paper rows for one tenant, plus one active default row.
            for name, updated in (("old paper", "2026-01-01"), ("new paper", "2026-06-01")):
                conn.execute(
                    text(
                        "INSERT INTO strategy_configs "
                        "(tenant_id, name, track, status, strategy_names, parameters_json, "
                        "created_at, updated_at) VALUES "
                        "('mig036', :name, 'user_paper', 'active', '[\"breakout\"]', '{}', "
                        ":updated, :updated)"
                    ),
                    {"name": name, "updated": updated},
                )
            conn.execute(
                text(
                    "INSERT INTO strategy_configs "
                    "(tenant_id, name, track, status, strategy_names, parameters_json, "
                    "created_at, updated_at) VALUES "
                    "('mig036', 'default', 'beacon_default', 'active', "
                    "'[\"trend-following\"]', '{}', now(), now())"
                )
            )

        command.upgrade(config, "20261215_000036_one_active_user_paper")
        with migrator.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT name, status FROM strategy_configs "
                    "WHERE tenant_id = 'mig036' ORDER BY name"
                )
            ).all()
            index_row = conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes WHERE indexname = "
                    "'uq_strategy_configs_one_active_user_paper_per_tenant'"
                )
            ).first()

        by_name = dict(rows)
        assert by_name["new paper"] == "active"
        assert by_name["old paper"] == "inactive"
        assert by_name["default"] == "active"
        assert index_row is not None
        assert "user_paper" in index_row[0]

        # A second active paper row for the tenant must now fail.
        with pytest.raises(Exception):
            with migrator.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO strategy_configs "
                        "(tenant_id, name, track, status, strategy_names, parameters_json, "
                        "created_at, updated_at) VALUES "
                        "('mig036', 'blocked paper', 'user_paper', 'active', "
                        "'[\"grid\"]', '{}', now(), now())"
                    )
                )

        command.downgrade(config, "20261215_000035_paper_ledger")
        with migrator.connect() as conn:
            gone = conn.execute(
                text(
                    "SELECT 1 FROM pg_indexes WHERE indexname = "
                    "'uq_strategy_configs_one_active_user_paper_per_tenant'"
                )
            ).first()
        assert gone is None
        command.upgrade(config, "head")
    finally:
        migrator.dispose()


def test_strategy_and_paper_tables_have_tenant_rls(postgres_db):
    """Strategy and paper tables enforce tenant isolation on PostgreSQL."""
    engine = postgres_db.get_bind()
    inspector = inspect(engine)
    for table in ("strategy_configs", "paper_accounts", "paper_ledger_entries"):
        assert table in inspector.get_table_names(), table

    rows = postgres_db.execute(
        text(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname IN ('strategy_configs', 'paper_accounts', 'paper_ledger_entries')"
        )
    ).all()
    by_name = {row[0]: (row[1], row[2]) for row in rows}
    for table in ("strategy_configs", "paper_accounts", "paper_ledger_entries"):
        assert by_name[table] == (True, True), table

    policies = postgres_db.execute(
        text(
            "SELECT tablename, policyname FROM pg_policies "
            "WHERE tablename IN ('strategy_configs', 'paper_accounts', 'paper_ledger_entries')"
        )
    ).all()
    policy_tables = {row[0] for row in policies}
    assert policy_tables == {"strategy_configs", "paper_accounts", "paper_ledger_entries"}

    # Tenant A sees only its own rows. Tenant B sees none of A's rows.
    tenant_a = Tenant(id="rls-a", name="RLS A", status="ACTIVE")
    tenant_b = Tenant(id="rls-b", name="RLS B", status="ACTIVE")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    # The config service writes an audit row with actor_user_id = 1, which
    # has a foreign key to app_users. Create that user row first.
    postgres_db.execute(
        text(
            "INSERT INTO app_users "
            "(id, public_id, tenant_id, owner_id, email, display_name, password_hash, "
            "is_active, created_at, updated_at) VALUES "
            "(1, 'u-rls-a', 'rls-a', 'owner-a', 'a@example.com', 'A', 'x', "
            "true, now(), now()) ON CONFLICT (id) DO NOTHING"
        )
    )
    postgres_db.commit()

    settings = Settings()
    scope_a = TenantScope(tenant_id="rls-a", actor_user_id=1, role="OWNER")
    created = StrategyConfigService(settings).create_user_paper_config(
        postgres_db, scope_a, name="A paper", strategy_names=["breakout"]
    )
    PaperLedgerService().create_account(
        postgres_db, scope_a, strategy_config_id=created["id"], initial_balance=500.0
    )

    set_database_tenant(postgres_db, "rls-a")
    assert len(postgres_db.scalars(select(StrategyConfig)).all()) == 1
    assert len(postgres_db.scalars(select(PaperAccount)).all()) == 1
    assert len(postgres_db.scalars(select(PaperLedgerEntry)).all()) == 1

    set_database_tenant(postgres_db, "rls-b")
    assert postgres_db.scalars(select(StrategyConfig)).all() == []
    assert postgres_db.scalars(select(PaperAccount)).all() == []
    assert postgres_db.scalars(select(PaperLedgerEntry)).all() == []

    _clear_tenant(postgres_db)
    assert postgres_db.scalars(select(StrategyConfig)).all() == []
    assert postgres_db.scalars(select(PaperAccount)).all() == []
    assert postgres_db.scalars(select(PaperLedgerEntry)).all() == []
