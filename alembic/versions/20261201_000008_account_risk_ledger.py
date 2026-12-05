"""Add durable account risk ledger.

Revision ID: 20261201_000008
Revises: 20261201_000007
Create Date: 2026-12-01 00:00:08
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261201_000008"
down_revision = "20261201_000007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "account_risk_ledger" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "account_risk_ledger",
        sa.Column("account_scope", sa.String(length=160), primary_key=True),
        sa.Column("current_day", sa.String(length=10), nullable=False),
        sa.Column("current_week", sa.String(length=10), nullable=False),
        sa.Column("day_start_equity", sa.Float(), nullable=False),
        sa.Column("week_start_equity", sa.Float(), nullable=False),
        sa.Column("high_water_equity", sa.Float(), nullable=False),
        sa.Column("current_equity", sa.Float(), nullable=False),
        sa.Column("consecutive_losses", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_account_risk_ledger_current_day", "account_risk_ledger", ["current_day"])
    op.create_index("ix_account_risk_ledger_current_week", "account_risk_ledger", ["current_week"])
    op.create_index("ix_account_risk_ledger_updated_at", "account_risk_ledger", ["updated_at"])


def downgrade() -> None:
    if "account_risk_ledger" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("account_risk_ledger")
