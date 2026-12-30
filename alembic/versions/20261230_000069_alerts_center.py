"""Add notification snooze and per-category alert preferences.

Revision ID: 20261230_000069_alerts_center
Revises: 20261230_000068_billing_webhook_rls
Create Date: 2026-12-30

* ``tenant_notifications.snoozed_until`` hides one notice until a later time.
* ``notification_preferences`` stores muted alert categories and quiet hours
  for one tenant, with forced RLS like every other tenant table.

The migration is a no-op for RLS on SQLite.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000069_alerts_center"
down_revision = "20261230_000068_billing_webhook_rls"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _column_exists(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {item["name"] for item in inspector.get_columns(table)}


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text('ALTER TABLE "notification_preferences" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('ALTER TABLE "notification_preferences" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "notification_preferences"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_tenant_isolation ON "notification_preferences" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if not _column_exists("tenant_notifications", "snoozed_until"):
        with op.batch_alter_table("tenant_notifications") as batch:
            batch.add_column(sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True))

    if "notification_preferences" not in set(sa.inspect(op.get_bind()).get_table_names()):
        op.create_table(
            "notification_preferences",
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("muted_categories", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("quiet_hours_start", sa.Integer(), nullable=True),
            sa.Column("quiet_hours_end", sa.Integer(), nullable=True),
            sa.Column("digest_frequency", sa.String(length=20), nullable=False, server_default="off"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("tenant_id"),
        )

    _rls()


def downgrade() -> None:
    if "notification_preferences" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("notification_preferences")
    if _column_exists("tenant_notifications", "snoozed_until"):
        with op.batch_alter_table("tenant_notifications") as batch:
            batch.drop_column("snoozed_until")
