"""Add usage counters for plan quotas (M2).

Revision ID: 20261213_000028_usage_counters
Revises: 20261213_000027_saas_plans
Create Date: 2026-12-13

One row per tenant, metric and period. The request path increments it, so a
quota answer never depends on the browser. Tenant data, so it gets a forced
row-level security policy on PostgreSQL and an entry in the RLS manifest.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261213_000028_usage_counters"
down_revision = "20261213_000027_saas_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_counters",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("metric", sa.String(length=60), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("tenant_id", "metric", "period_start", name="pk_usage_counters"),
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text('ALTER TABLE "usage_counters" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text('ALTER TABLE "usage_counters" FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "usage_counters"'))
        op.execute(
            sa.text(
                "CREATE POLICY beacon_tenant_isolation ON \"usage_counters\" "
                "USING (tenant_id = current_setting('app.tenant_id', true)) "
                "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )


def downgrade() -> None:
    op.drop_table("usage_counters")
