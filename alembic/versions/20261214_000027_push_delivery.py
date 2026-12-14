"""Track push delivery per user so broadcasts are not repeated forever.

Revision ID: 20261214_000027_push_delivery
Revises: 20261214_000026_web_push
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261214_000027_push_delivery"
down_revision = "20261214_000026_web_push"
branch_labels = None
depends_on = None

TABLE = "push_notification_deliveries"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE in set(inspector.get_table_names()):
        return

    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("notification_id", sa.Integer(), sa.ForeignKey("push_notifications.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("notification_id", "user_id", name="uq_push_notification_delivery"),
    )
    for column in ("tenant_id", "notification_id", "user_id", "delivered_at"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])

    if bind.dialect.name == "postgresql":
        op.execute(f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{TABLE}"')
        op.execute(
            f"""CREATE POLICY beacon_tenant_isolation ON "{TABLE}"
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"""
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE not in set(inspector.get_table_names()):
        return
    if bind.dialect.name == "postgresql":
        op.execute(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{TABLE}"')
    op.drop_table(TABLE)
