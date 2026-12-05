"""Add signal-to-outcome strategy attribution.

Revision ID: 20261201_000009
Revises: 20261201_000008
Create Date: 2026-12-01 00:00:09
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261201_000009"
down_revision = "20261201_000008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "strategy_trade_attribution" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "strategy_trade_attribution",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_trade_id", sa.Integer(), sa.ForeignKey("trades.id"), nullable=False),
        sa.Column("exit_trade_id", sa.Integer(), sa.ForeignKey("trades.id"), nullable=True),
        sa.Column("strategy_id", sa.String(length=80), nullable=False),
        sa.Column("signal_action", sa.String(length=8), nullable=False),
        sa.Column("raw_confidence", sa.Float(), nullable=False),
        sa.Column("allocation_weight", sa.Float(), nullable=False),
        sa.Column("calibrated_probability", sa.Float(), nullable=False),
        sa.Column("regime", sa.String(length=40), nullable=False),
        sa.Column("timeframe", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="OPEN"),
        sa.Column("realized_pnl", sa.Float(), nullable=True),
        sa.Column("realized_return", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("entry_trade_id", "strategy_id", name="uq_strategy_attribution_entry_strategy"),
    )
    for column in ("entry_trade_id", "exit_trade_id", "strategy_id", "regime", "timeframe", "status", "created_at", "closed_at"):
        op.create_index(f"ix_strategy_trade_attribution_{column}", "strategy_trade_attribution", [column])


def downgrade() -> None:
    if "strategy_trade_attribution" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("strategy_trade_attribution")
