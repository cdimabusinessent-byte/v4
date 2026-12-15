"""Per-tenant strategy scorecards (TODO item 15, Phase 2).

Revision ID: 20261215_000037_tenant_strategy_scorecards
Revises: 20261215_000036_one_active_user_paper
Create Date: 2026-12-15

What this migration does:

* creates ``tenant_strategy_scorecards`` (one saved results snapshot
  per tenant strategy config version);
* gives the table a forced row-level security policy on PostgreSQL.

A scorecard never mixes paper trades with live trades and never mixes
two configs. The beacon default track reads live trades only. A user
paper track reads paper trades only.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_000037_tenant_strategy_scorecards"
down_revision = "20261215_000036_one_active_user_paper"
branch_labels = None
depends_on = None

TENANT_TABLES = ("tenant_strategy_scorecards",)
INDEX_NAME = "uq_tenant_strategy_scorecards_config_version"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"'))
            op.execute(
                sa.text(
                    f"CREATE POLICY beacon_tenant_isolation ON \"{table}\" "
                    "USING (tenant_id = current_setting('app.tenant_id', true)) "
                    "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
                )
            )


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("tenant_strategy_scorecards"):
        op.create_table(
            "tenant_strategy_scorecards",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("strategy_config_id", sa.Integer(), nullable=False),
            sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("track", sa.String(length=20), nullable=False, server_default="user_paper"),
            sa.Column("evaluation_stage", sa.String(length=32), nullable=False, server_default="PAPER_TRADING"),
            sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_return_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("expectancy", sa.Float(), nullable=False, server_default="0"),
            sa.Column("sharpe_ratio", sa.Float(), nullable=False, server_default="0"),
            sa.Column("sortino_ratio", sa.Float(), nullable=False, server_default="0"),
            sa.Column("profit_factor", sa.Float(), nullable=False, server_default="0"),
            sa.Column("win_rate_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("average_win", sa.Float(), nullable=False, server_default="0"),
            sa.Column("average_loss", sa.Float(), nullable=False, server_default="0"),
            sa.Column("max_drawdown_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("maximum_consecutive_losses", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_realized_pnl", sa.Float(), nullable=False, server_default="0"),
            sa.Column("total_fees", sa.Float(), nullable=False, server_default="0"),
            sa.Column("has_enough_evidence", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()),
            sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("track IN ('beacon_default', 'user_paper')", name="ck_tenant_scorecards_track"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["strategy_config_id"], ["strategy_configs.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id",
                "strategy_config_id",
                "config_version",
                "track",
                name=INDEX_NAME,
            ),
        )
        for column in (
            "tenant_id",
            "strategy_config_id",
            "config_version",
            "track",
            "evaluation_stage",
            "has_enough_evidence",
            "evaluated_at",
            "updated_at",
        ):
            op.create_index(f"ix_tenant_strategy_scorecards_{column}", "tenant_strategy_scorecards", [column])
    _rls()


def downgrade() -> None:
    if _table_exists("tenant_strategy_scorecards"):
        op.drop_table("tenant_strategy_scorecards")
