"""PostgreSQL checks for the tenant scorecard migration (TODO item 15).

These tests run only when RUN_POSTGRES_TESTS=1 and a test PostgreSQL URL
is set (conftest skips them otherwise, same rule as the other
PostgreSQL tests).

They prove, on a real PostgreSQL server:

* migration 000037_ tenant_strategy_scorecards upgrades and downgrades
  cleanly;
* tenant_strategy_scorecards has row level security on and forced, a
  tenant policy, and tenant isolation through the app role;
* the scorecard service builds the right card on PostgreSQL: paper
  trades only for a paper config, live trades only for the default
  config, and no rows for another tenant.
"""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import StrategyConfig, Tenant, TenantStrategyScorecard, Trade
from app.services.strategy_configs import StrategyConfigService
from app.services.strategy_runtime import set_database_tenant
from app.services.tenancy import TenantScope
from app.services.tenant_scorecards import TenantScorecardService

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


def _sell(db, tenant_id: str, *, config_id: int, pnl: float, pct: float, is_dry_run: bool) -> None:
    db.add(
        Trade(
            tenant_id=tenant_id,
            symbol="EURUSD",
            side="SELL",
            quantity=0.1,
            price=1.1,
            quote_amount=100.0,
            rsi_value=50.0,
            signal="SELL",
            status="SIMULATED" if is_dry_run else "FILLED",
            is_dry_run=is_dry_run,
            strategy_config_id=config_id,
            realized_pnl=pnl,
            realized_pnl_pct=pct,
            fee_amount=1.0,
        )
    )
    db.commit()


def test_migration_000037_upgrades_and_downgrades(postgres_engine, postgres_admin_url):
    """000037 creates the table with RLS, downgrade drops it, upgrade restores it."""
    migrator = create_engine(_migrator_url(postgres_admin_url), pool_pre_ping=True)
    try:
        config = _alembic_config(_migrator_url(postgres_admin_url))
        # Fixture setup already migrated to head. Step down past 000037.
        command.downgrade(config, "20261215_000036_one_active_user_paper")
        inspector = inspect(migrator)
        assert "tenant_strategy_scorecards" not in inspector.get_table_names()

        command.upgrade(config, "20261215_000037_tenant_strategy_scorecards")
        inspector = inspect(migrator)
        assert "tenant_strategy_scorecards" in inspector.get_table_names()
        columns = {row["name"] for row in inspector.get_columns("tenant_strategy_scorecards")}
        for expected in (
            "id", "tenant_id", "strategy_config_id", "config_version", "track",
            "sample_size", "total_realized_pnl", "has_enough_evidence",
            "evaluated_at", "updated_at",
        ):
            assert expected in columns, expected

        with migrator.connect() as conn:
            rls = conn.execute(
                text(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE relname = 'tenant_strategy_scorecards'"
                )
            ).first()
            assert rls == (True, True)
            policy = conn.execute(
                text(
                    "SELECT policyname FROM pg_policies "
                    "WHERE tablename = 'tenant_strategy_scorecards'"
                )
            ).first()
            assert policy is not None

        command.downgrade(config, "20261215_000036_one_active_user_paper")
        assert "tenant_strategy_scorecards" not in inspect(migrator).get_table_names()

        command.upgrade(config, "head")
        assert "tenant_strategy_scorecards" in inspect(migrator).get_table_names()
    finally:
        migrator.dispose()


def test_scorecard_table_has_tenant_rls_and_service_isolation(postgres_db):
    """Scorecards enforce tenant isolation and build per-track cards on PostgreSQL."""
    engine = postgres_db.get_bind()
    inspector = inspect(engine)
    assert "tenant_strategy_scorecards" in inspector.get_table_names()

    rows = postgres_db.execute(
        text(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname = 'tenant_strategy_scorecards'"
        )
    ).all()
    assert rows and rows[0][1:] == (True, True)

    policies = postgres_db.execute(
        text(
            "SELECT tablename, policyname FROM pg_policies "
            "WHERE tablename = 'tenant_strategy_scorecards'"
        )
    ).all()
    assert policies

    tenant_a = Tenant(id="sc-pg-a", name="SC PG A", status="ACTIVE")
    tenant_b = Tenant(id="sc-pg-b", name="SC PG B", status="ACTIVE")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    postgres_db.execute(
        text(
            "INSERT INTO app_users "
            "(id, public_id, tenant_id, owner_id, email, display_name, password_hash, "
            "is_active, created_at, updated_at) VALUES "
            "(1, 'u-sc-pg-a', 'sc-pg-a', 'owner-sc-a', 'sc-a@example.com', 'A', 'x', "
            "true, now(), now()) ON CONFLICT (id) DO NOTHING"
        )
    )
    postgres_db.commit()

    settings = Settings()
    scope_a = TenantScope(tenant_id="sc-pg-a", actor_user_id=1, role="OWNER")
    config_service = StrategyConfigService(settings)
    default = config_service.ensure_beacon_default(postgres_db, scope_a)
    paper = config_service.create_user_paper_config(
        postgres_db, scope_a, name="PG paper", strategy_names=["breakout"]
    )

    # Two closed paper sells and one closed live sell. Each track must
    # count only its own trades.
    _sell(postgres_db, "sc-pg-a", config_id=paper["id"], pnl=10.0, pct=2.0, is_dry_run=True)
    _sell(postgres_db, "sc-pg-a", config_id=paper["id"], pnl=-4.0, pct=-1.0, is_dry_run=True)
    _sell(postgres_db, "sc-pg-a", config_id=paper["id"], pnl=999.0, pct=99.0, is_dry_run=False)
    _sell(postgres_db, "sc-pg-a", config_id=default["id"], pnl=20.0, pct=4.0, is_dry_run=False)
    _sell(postgres_db, "sc-pg-a", config_id=default["id"], pnl=888.0, pct=88.0, is_dry_run=True)

    scorecards = TenantScorecardService(settings)
    paper_card = scorecards.get_scorecard(postgres_db, scope_a, paper["id"])
    assert paper_card["sample_size"] == 2
    assert paper_card["total_realized_pnl"] == 6.0
    assert paper_card["track"] == "user_paper"
    assert paper_card["disclaimer"] == "Simulated results. Not real trading results."

    live_card = scorecards.get_scorecard(postgres_db, scope_a, default["id"])
    assert live_card["sample_size"] == 1
    assert live_card["total_realized_pnl"] == 20.0
    assert live_card["track"] == "beacon_default"
    assert live_card["disclaimer"] is None

    set_database_tenant(postgres_db, "sc-pg-a")
    assert len(postgres_db.scalars(select(TenantStrategyScorecard)).all()) == 2

    set_database_tenant(postgres_db, "sc-pg-b")
    assert postgres_db.scalars(select(TenantStrategyScorecard)).all() == []

    _clear_tenant(postgres_db)
    assert postgres_db.scalars(select(TenantStrategyScorecard)).all() == []

    with pytest.raises(Exception):
        scorecards.get_scorecard(
            postgres_db, TenantScope(tenant_id="sc-pg-b", actor_user_id=1, role="OWNER"), paper["id"]
        )
