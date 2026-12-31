"""Add daily risk history snapshots.

Revision ID: 20261230_000077_risk_history
Revises: 20261230_000076_paper_share_links
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000077_risk_history"
down_revision = "20261230_000076_paper_share_links"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "risk_history_snapshots" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "risk_history_snapshots" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "risk_history_snapshots"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "risk_history_snapshots" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "risk_history_snapshots" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "risk_history_snapshots",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("account_scope", sa.String(length=160), nullable=False),
            sa.Column("day_key", sa.String(length=10), nullable=False),
            sa.Column("daily_loss_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("drawdown_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("equity", sa.Float(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.UniqueConstraint("tenant_id", "account_scope", "day_key", name="uq_risk_history_day"),
        )
        op.create_index("ix_risk_history_snapshots_tenant_id", "risk_history_snapshots", ["tenant_id"])
        op.create_index("ix_risk_history_snapshots_day_key", "risk_history_snapshots", ["day_key"])
    _rls()


def downgrade() -> None:
    if "risk_history_snapshots" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("risk_history_snapshots")
