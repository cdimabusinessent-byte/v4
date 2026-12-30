from __future__ import annotations

from app.models import Base
from app.services.rls_manifest import RLS_TENANT_TABLES


def test_rls_manifest_is_unique_and_tenant_scoped() -> None:
    assert len(RLS_TENANT_TABLES) == len(set(RLS_TENANT_TABLES))

    for table_name in RLS_TENANT_TABLES:
        table = Base.metadata.tables.get(table_name)
        assert table is not None, f"{table_name} is missing from the ORM metadata"
        if table_name == "referral_attributions":
            # A two-tenant link table: the policy checks both sides.
            assert "referrer_tenant_id" in table.columns
            assert "referred_tenant_id" in table.columns
        else:
            assert "tenant_id" in table.columns, f"{table_name} has no tenant_id column"


def test_rls_manifest_excludes_auth_and_global_catalog_tables() -> None:
    # These tables are intentionally handled outside tenant RLS: authentication
    # happens before a tenant is known, and the strategy catalog is global.
    for table_name in (
        "app_users",
        "mobile_sessions",
        "tenant_memberships",
        "tenants",
        "strategy_registry",
        "strategy_scorecards",
    ):
        assert table_name not in RLS_TENANT_TABLES


def test_rls_manifest_includes_api_keys_and_notifications() -> None:
    # Migration 20261213_000031 enables forced RLS on both tables. The
    # startup guard and the PostgreSQL policy test read this manifest, so
    # both tables must be listed or the check silently skips them.
    assert "personal_api_keys" in RLS_TENANT_TABLES
    assert "tenant_notifications" in RLS_TENANT_TABLES


def test_rls_manifest_includes_strategy_configs_and_paper_ledger() -> None:
    # Migration 20261215_000034 enables forced RLS on strategy_configs.
    # Migration 20261215_000035 enables forced RLS on the paper ledger tables.
    assert "strategy_configs" in RLS_TENANT_TABLES
    assert "paper_accounts" in RLS_TENANT_TABLES
    assert "paper_ledger_entries" in RLS_TENANT_TABLES
    assert "tenant_strategy_scorecards" in RLS_TENANT_TABLES


def test_rls_manifest_includes_intelligence_preferences() -> None:
    # Migration 20261227_000054 enables forced RLS on tenant preferences.
    assert "intelligence_user_preferences" in RLS_TENANT_TABLES


def test_rls_manifest_includes_referral_tables() -> None:
    # Migration 20261230_000067 enables forced RLS on both referral tables.
    assert "referral_codes" in RLS_TENANT_TABLES
    assert "referral_attributions" in RLS_TENANT_TABLES


def test_rls_manifest_includes_alerts_and_rewards() -> None:
    # Migrations 20261230_000069 and 000070 enable forced RLS on both tables.
    assert "notification_preferences" in RLS_TENANT_TABLES
    assert "referral_rewards" in RLS_TENANT_TABLES
