"""Disable automatic RLS on the global tables

Revision ID: 20261214_000033_global_tables_rls
Revises: 20261214_000032_merge_api_keys_and_push
Create Date: 2026-12-14

Supabase runs an ``ensure_rls`` event trigger that turns on ROW LEVEL SECURITY
for every table created in the public schema. Our tenant tables get forced RLS
and a tenant policy from their own migrations, so that is fine. The global
tables have no ``tenant_id`` column, so they get RLS with no policy: the
``beacon_app`` role then reads zero rows and cannot insert.

On a fresh Supabase project that breaks startup, because the app seeds
``strategy_registry`` through ``beacon_app`` and gets:
``new row violates row-level security policy for table "strategy_registry"``.

This revision turns RLS off only for tables that have no policy at all, so it
can never weaken a tenant table that already has one.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261214_000033_global_tables_rls"
down_revision = "20261214_000032_merge_api_keys_and_push"
branch_labels = None
depends_on = None


# Global tables: shared by every tenant, filtered in application queries, never
# isolated by a row policy.
GLOBAL_TABLES = (
    "alembic_version",
    "app_users",
    "auth_rate_limit_entries",
    "mobile_sessions",
    "password_reset_tokens",
    "plans",
    "registration_invites",
    "strategy_registry",
    "strategy_scorecards",
    "tenant_memberships",
    "tenants",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    existing = set(sa.inspect(bind).get_table_names())
    for table in GLOBAL_TABLES:
        if table not in existing:
            continue
        policy_count = bind.execute(
            sa.text(
                "SELECT count(*) FROM pg_policies "
                "WHERE schemaname = 'public' AND tablename = :table_name"
            ),
            {"table_name": table},
        ).scalar_one()
        if policy_count:
            # A policy exists, so the table is deliberately isolated. Leave it.
            continue
        op.execute(sa.text(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    # The previous state was set by the host's event trigger, not by this
    # revision, so there is nothing faithful to restore. Re-running the trigger
    # on the next table creation re-applies it.
    pass
