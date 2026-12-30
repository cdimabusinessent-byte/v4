"""Add referral renewal reward rows with forced RLS.

Revision ID: 20261230_000070_referral_rewards
Revises: 20261230_000069_alerts_center
Create Date: 2026-12-30

One row per earned 10% renewal reward. The row is tenant-owned, so it gets
forced RLS and an entry in the RLS manifest.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000070_referral_rewards"
down_revision = "20261230_000069_alerts_center"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "referral_rewards" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "referral_rewards" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "referral_rewards"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "referral_rewards" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if not _table_exists("referral_rewards"):
        op.create_table(
            "referral_rewards",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("percent", sa.Integer(), nullable=False, server_default="10"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="earned"),
            sa.Column("earned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("applied_invoice_id", sa.String(length=160), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("applied_invoice_id", name="uq_referral_reward_applied_invoice"),
        )
        op.create_index("ix_referral_rewards_tenant_id", "referral_rewards", ["tenant_id"])
        op.create_index("ix_referral_rewards_status", "referral_rewards", ["status"])
        op.create_index("ix_referral_rewards_applied_invoice_id", "referral_rewards", ["applied_invoice_id"])

    _rls()


def downgrade() -> None:
    if _table_exists("referral_rewards"):
        op.drop_table("referral_rewards")
