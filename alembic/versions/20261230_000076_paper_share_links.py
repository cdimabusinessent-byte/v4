"""Add revocable paper track-record share links.

Revision ID: 20261230_000076_paper_share_links
Revises: 20261230_000075_annual_plans
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000076_paper_share_links"
down_revision = "20261230_000075_annual_plans"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"
SHARE_TOKEN = "current_setting('app.share_token', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "paper_share_links" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "paper_share_links" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "paper_share_links"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "paper_share_links" '
            f"USING (tenant_id = {TENANT} OR (enabled = true AND token = {SHARE_TOKEN})) "
            f"WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "paper_share_links" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "paper_share_links",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("token", sa.String(length=64), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        )
        op.create_index("ix_paper_share_links_tenant_id", "paper_share_links", ["tenant_id"])
        op.create_index("ix_paper_share_links_token", "paper_share_links", ["token"], unique=True)
    _rls()


def downgrade() -> None:
    if "paper_share_links" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("paper_share_links")
