"""Add explicit position-management state machine.

Revision ID: 20261202_000012
Revises: 20261202_000011
Create Date: 2026-12-02 00:00:12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261202_000012"
down_revision = "20261202_000011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "position_management_state" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "position_management_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("entry_trade_id", sa.Integer(), sa.ForeignKey("trades.id"), nullable=False, unique=True),
        sa.Column("execution_symbol", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("initial_stop", sa.Float(), nullable=False),
        sa.Column("current_stop", sa.Float(), nullable=False),
        sa.Column("take_profit", sa.Float(), nullable=True),
        sa.Column("initial_quantity", sa.Float(), nullable=False),
        sa.Column("remaining_quantity", sa.Float(), nullable=False),
        sa.Column("highest_price", sa.Float(), nullable=False),
        sa.Column("policy_json", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    for column in ("entry_trade_id", "execution_symbol", "stage", "opened_at", "updated_at", "closed_at"):
        op.create_index(f"ix_position_management_state_{column}", "position_management_state", [column], unique=column == "entry_trade_id")


def downgrade() -> None:
    if "position_management_state" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("position_management_state")
