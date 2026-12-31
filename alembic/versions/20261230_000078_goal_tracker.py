"""Add informational tenant goals.

Revision ID: 20261230_000078_goal_tracker
Revises: 20261230_000077_risk_history
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000078_goal_tracker"
down_revision = "20261230_000077_risk_history"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "tenant_goals" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "tenant_goals" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "tenant_goals"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "tenant_goals" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "tenant_goals" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "tenant_goals",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("title", sa.String(length=120), nullable=False),
            sa.Column("target_value", sa.Float(), nullable=False),
            sa.Column("current_value", sa.Float(), nullable=False, server_default="0"),
            sa.Column("unit", sa.String(length=24), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        )
        op.create_index("ix_tenant_goals_tenant_id", "tenant_goals", ["tenant_id"])
    _rls()


def downgrade() -> None:
    if "tenant_goals" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("tenant_goals")
