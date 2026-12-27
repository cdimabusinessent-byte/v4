"""Disable automatic RLS on global tables created after 20261214_000033.

Revision ID: 20261227_000059_global_rls_cleanup
Revises: 20261227_000058_market_candle_cache
Create Date: 2026-12-27

Supabase runs an ``ensure_rls`` event trigger that turns on ROW LEVEL SECURITY
for every table created in the public schema. Tenant tables get forced RLS and
a tenant policy from their own migrations. Global tables (no ``tenant_id``) get
RLS with no policy, so ``beacon_app`` reads zero rows and cannot insert.

Migration 20261214_000033 handled the tables that existed then. Later
migrations (AI companion, Market Intelligence, candle cache) created new
global tables that the trigger protected again. This revision disables RLS on
every table that has RLS on but no policy, so it can never weaken a tenant
table that already has one.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261227_000059_global_rls_cleanup"
down_revision = "20261227_000058_market_candle_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    tables = sa.inspect(bind).get_table_names()
    for table in tables:
        policy_count = bind.execute(
            sa.text(
                "SELECT count(*) FROM pg_policies "
                "WHERE schemaname = current_schema() AND tablename = :table_name"
            ),
            {"table_name": table},
        ).scalar_one()
        rls_on = bind.execute(
            sa.text(
                "SELECT c.relrowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = current_schema() AND c.relname = :table_name"
            ),
            {"table_name": table},
        ).scalar()
        if not rls_on:
            continue
        if policy_count:
            # A policy exists, so the table is deliberately isolated. Leave it.
            continue
        op.execute(sa.text(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    pass
