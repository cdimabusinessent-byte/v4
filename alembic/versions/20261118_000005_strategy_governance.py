"""Add strategy lifecycle registry and performance scorecards.

Revision ID: 20261118_000005
Revises: 20260408_000004
Create Date: 2026-11-18 00:00:05
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261118_000005"
down_revision = "20260408_000004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "strategy_registry" not in tables:
        op.create_table(
            "strategy_registry",
            sa.Column("strategy_id", sa.String(length=80), primary_key=True),
            sa.Column("display_name", sa.String(length=120), nullable=False),
            sa.Column("hypothesis", sa.Text(), nullable=False, server_default=""),
            sa.Column("supported_timeframes", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("suitable_regimes", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("lifecycle_stage", sa.String(length=32), nullable=False, server_default="RESEARCH"),
            sa.Column("enabled_for_signals", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("status_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_strategy_registry_lifecycle_stage", "strategy_registry", ["lifecycle_stage"])
        op.create_index("ix_strategy_registry_enabled_for_signals", "strategy_registry", ["enabled_for_signals"])
        op.create_index("ix_strategy_registry_created_at", "strategy_registry", ["created_at"])
        op.create_index("ix_strategy_registry_updated_at", "strategy_registry", ["updated_at"])

    tables = set(sa.inspect(bind).get_table_names())
    if "strategy_scorecards" not in tables:
        op.create_table(
            "strategy_scorecards",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("strategy_id", sa.String(length=80), sa.ForeignKey("strategy_registry.strategy_id"), nullable=False),
            sa.Column("evaluation_stage", sa.String(length=32), nullable=False),
            sa.Column("sample_size", sa.Integer(), nullable=False),
            sa.Column("total_return_pct", sa.Float(), nullable=False),
            sa.Column("expectancy", sa.Float(), nullable=False),
            sa.Column("sharpe_ratio", sa.Float(), nullable=False),
            sa.Column("sortino_ratio", sa.Float(), nullable=False),
            sa.Column("profit_factor", sa.Float(), nullable=False),
            sa.Column("win_rate_pct", sa.Float(), nullable=False),
            sa.Column("average_win", sa.Float(), nullable=False),
            sa.Column("average_loss", sa.Float(), nullable=False),
            sa.Column("max_drawdown_pct", sa.Float(), nullable=False),
            sa.Column("maximum_consecutive_losses", sa.Integer(), nullable=False),
            sa.Column("turnover", sa.Float(), nullable=False, server_default="0"),
            sa.Column("transaction_costs", sa.Float(), nullable=False, server_default="0"),
            sa.Column("correlation_to_portfolio", sa.Float(), nullable=True),
            sa.Column("marginal_sharpe_delta", sa.Float(), nullable=True),
            sa.Column("marginal_drawdown_delta_pct", sa.Float(), nullable=True),
            sa.Column("improves_portfolio", sa.Boolean(), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_strategy_scorecards_strategy_id", "strategy_scorecards", ["strategy_id"])
        op.create_index("ix_strategy_scorecards_evaluation_stage", "strategy_scorecards", ["evaluation_stage"])
        op.create_index("ix_strategy_scorecards_evaluated_at", "strategy_scorecards", ["evaluated_at"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "strategy_scorecards" in tables:
        op.drop_table("strategy_scorecards")
    if "strategy_registry" in tables:
        op.drop_table("strategy_registry")
