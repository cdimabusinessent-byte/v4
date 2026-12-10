from __future__ import annotations

from app.models import Base
from app.services.rls_manifest import RLS_TENANT_TABLES


def test_rls_manifest_is_unique_and_tenant_scoped() -> None:
    assert len(RLS_TENANT_TABLES) == len(set(RLS_TENANT_TABLES))

    for table_name in RLS_TENANT_TABLES:
        table = Base.metadata.tables.get(table_name)
        assert table is not None, f"{table_name} is missing from the ORM metadata"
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
