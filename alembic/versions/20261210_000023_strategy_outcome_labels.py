"""Add outcome labels and the rule-set version to strategy attribution.

Revision ID: 20261210_000023_strategy_outcome_labels
Revises: 20261202_000022_execution_cost_tenant
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261210_000023_strategy_outcome_labels"
down_revision = "20261202_000022_execution_cost_tenant"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    ("hit_target", sa.Boolean()),
    ("net_positive", sa.Boolean()),
    ("entry_stop_loss", sa.Float()),
    ("entry_take_profit", sa.Float()),
    ("strategy_version", sa.String(40)),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "strategy_trade_attribution" not in set(inspector.get_table_names()):
        return
    existing = {column["name"] for column in inspector.get_columns("strategy_trade_attribution")}
    for name, column_type in NEW_COLUMNS:
        if name not in existing:
            op.add_column("strategy_trade_attribution", sa.Column(name, column_type, nullable=True))
    indexes = {index["name"] for index in inspector.get_indexes("strategy_trade_attribution")}
    if "ix_strategy_attribution_cell" not in indexes:
        op.create_index(
            "ix_strategy_attribution_cell",
            "strategy_trade_attribution",
            ["strategy_id", "timeframe", "regime", "status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "strategy_trade_attribution" not in set(inspector.get_table_names()):
        return
    indexes = {index["name"] for index in inspector.get_indexes("strategy_trade_attribution")}
    if "ix_strategy_attribution_cell" in indexes:
        op.drop_index("ix_strategy_attribution_cell", table_name="strategy_trade_attribution")
    existing = {column["name"] for column in inspector.get_columns("strategy_trade_attribution")}
    for name, _column_type in reversed(NEW_COLUMNS):
        if name in existing:
            with op.batch_alter_table("strategy_trade_attribution") as batch_op:
                batch_op.drop_column(name)
