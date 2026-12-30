"""Add user-created alert rules.

Revision ID: 20261230_000072_alert_builder
Revises: 20261230_000071_paper_journal
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000072_alert_builder"
down_revision = "20261230_000071_paper_journal"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "alert_rules" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "alert_rules" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "alert_rules"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "alert_rules" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if "alert_rules" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "alert_rules",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("alert_type", sa.String(length=20), nullable=False),
            sa.Column("symbol", sa.String(length=40), nullable=True),
            sa.Column("condition_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("channels_json", sa.Text(), nullable=False, server_default='["in_app"]'),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        )
        op.create_index("ix_alert_rules_tenant_id", "alert_rules", ["tenant_id"])
        op.create_index("ix_alert_rules_alert_type", "alert_rules", ["alert_type"])
    _rls()


def downgrade() -> None:
    if "alert_rules" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("alert_rules")
