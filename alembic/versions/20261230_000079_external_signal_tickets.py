"""Add external signal tickets.

Revision ID: 20261230_000079_external_signal_tickets
Revises: 20261230_000078_goal_tracker
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000079_external_signal_tickets"
down_revision = "20261230_000078_goal_tracker"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "external_signal_tickets" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "external_signal_tickets" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "external_signal_tickets"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "external_signal_tickets" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "external_signal_tickets" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "external_signal_tickets",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("symbol", sa.String(length=40), nullable=False),
            sa.Column("side", sa.String(length=10), nullable=False, server_default="BUY"),
            sa.Column("order_type", sa.String(length=10), nullable=False, server_default="MARKET"),
            sa.Column("reference_price", sa.Float(), nullable=True),
            sa.Column("stop_loss", sa.Float(), nullable=True),
            sa.Column("take_profit", sa.Float(), nullable=True),
            sa.Column("risk_pct", sa.Float(), nullable=True),
            sa.Column("lot_size", sa.Float(), nullable=True),
            sa.Column("risk_amount", sa.Float(), nullable=True),
            sa.Column("equity_snapshot", sa.Float(), nullable=True),
            sa.Column("quote_snapshot", sa.Float(), nullable=True),
            sa.Column("execution_mode", sa.String(length=10), nullable=True),
            sa.Column("source_label", sa.String(length=120), nullable=True),
            sa.Column("raw_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="DRAFT"),
            sa.Column("error", sa.String(length=255), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        )
        op.create_index("ix_external_signal_tickets_tenant_id", "external_signal_tickets", ["tenant_id"])
        op.create_index("ix_external_signal_tickets_symbol", "external_signal_tickets", ["symbol"])
    _rls()


def downgrade() -> None:
    if "external_signal_tickets" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("external_signal_tickets")
