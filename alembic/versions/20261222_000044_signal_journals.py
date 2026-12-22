"""Add signal_journals table for daily report context.

Revision ID: 20261222_000044_signal_journals
Revises: 20261222_000043_mfa
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_000044_signal_journals"
down_revision = "20261222_000043_mfa"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists("signal_journals"):
        return
    op.create_table(
        "signal_journals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False, index=True),
        sa.Column("trade_id", sa.Integer(), sa.ForeignKey("trades.id"), nullable=True, index=True),
        sa.Column("symbol", sa.String(length=20), nullable=False, index=True),
        sa.Column("signal", sa.String(length=12), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("candle_snapshot", sa.Text(), nullable=True),
        sa.Column("news_context", sa.Text(), nullable=True),
        sa.Column("strategy_config_id", sa.Integer(), nullable=True, index=True),
        sa.Column("strategy_config_version", sa.Integer(), nullable=True),
        sa.Column("model_version", sa.String(length=255), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    if _table_exists("signal_journals"):
        op.drop_table("signal_journals")
