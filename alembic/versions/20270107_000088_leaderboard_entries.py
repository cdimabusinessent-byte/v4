"""Add opt-in paper leaderboard entries.

Revision ID: 20270107_000088_leaderboard_entries
Revises: 20270106_000087_strategy_assistant_chat
Create Date: 2027-01-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270107_000088_leaderboard_entries"
down_revision = "20270106_000087_strategy_assistant_chat"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "leaderboard_entries" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "leaderboard_entries" FORCE ROW LEVEL SECURITY'))
    # Public read: only opted-in, not withdrawn rows. This is the deliberate
    # cross-tenant read for the public board. It exposes only snapshot fields.
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_leaderboard_public_read ON "leaderboard_entries"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_leaderboard_public_read ON "leaderboard_entries" '
            "FOR SELECT USING (opted_in = true AND withdrawn_at IS NULL)"
        )
    )
    # Tenant read/write: the owner tenant sees all its rows and can change or
    # delete them. Other tenants cannot change a public row.
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_leaderboard_tenant_write ON "leaderboard_entries"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_leaderboard_tenant_write ON "leaderboard_entries" '
            f"FOR ALL USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "leaderboard_entries" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "leaderboard_entries",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("strategy_config_id", sa.Integer(), nullable=False),
            sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("track", sa.String(length=20), nullable=False, server_default="user_paper"),
            sa.Column("period", sa.String(length=7), nullable=False),
            sa.Column("pseudonym", sa.String(length=24), nullable=False),
            sa.Column("strategy_name", sa.String(length=80), nullable=False),
            sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_return_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("win_rate_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("profit_factor", sa.Float(), nullable=False, server_default="0"),
            sa.Column("sharpe_ratio", sa.Float(), nullable=False, server_default="0"),
            sa.Column("max_drawdown_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("opted_in", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("consent_version", sa.String(length=20), nullable=False, server_default=""),
            sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("track = 'user_paper'", name="ck_leaderboard_entries_paper_only"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.ForeignKeyConstraint(["strategy_config_id"], ["strategy_configs.id"], ondelete="CASCADE"),
            sa.UniqueConstraint(
                "tenant_id", "strategy_config_id", "period",
                name="uq_leaderboard_entries_config_period",
            ),
        )
        op.create_index("ix_leaderboard_entries_tenant_id", "leaderboard_entries", ["tenant_id"])
        op.create_index("ix_leaderboard_entries_user_id", "leaderboard_entries", ["user_id"])
        op.create_index(
            "ix_leaderboard_entries_strategy_config_id", "leaderboard_entries", ["strategy_config_id"]
        )
        op.create_index("ix_leaderboard_entries_period", "leaderboard_entries", ["period"])
        op.create_index("ix_leaderboard_entries_opted_in", "leaderboard_entries", ["opted_in"])
        op.create_index("ix_leaderboard_entries_withdrawn_at", "leaderboard_entries", ["withdrawn_at"])
    _rls()


def downgrade() -> None:
    if "leaderboard_entries" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("leaderboard_entries")
