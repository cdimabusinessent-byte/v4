"""Add durable central risk decisions.

Revision ID: 20261202_000011
Revises: 20261202_000010
Create Date: 2026-12-02 00:00:11
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261202_000011"
down_revision = "20261202_000010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "risk_decisions" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "risk_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("account_scope", sa.String(length=160), nullable=False),
        sa.Column("execution_symbol", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("approved", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("rules_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("account_scope", "execution_symbol", "action", "approved", "created_at"):
        op.create_index(f"ix_risk_decisions_{column}", "risk_decisions", [column])


def downgrade() -> None:
    if "risk_decisions" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("risk_decisions")
