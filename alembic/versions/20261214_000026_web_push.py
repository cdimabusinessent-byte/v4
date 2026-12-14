"""Add web push subscriptions and the generic notification queue.

Revision ID: 20261214_000026_web_push
Revises: 20261211_000025_merge_tenant_and_labels
Create Date: 2026-12-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261214_000026_web_push"
down_revision = "20261211_000025_merge_tenant_and_labels"
branch_labels = None
depends_on = None

TENANT_TABLES = ("push_subscriptions", "push_notifications")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "push_subscriptions" not in tables:
        op.create_table(
            "push_subscriptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("mobile_sessions.id"), nullable=True),
            sa.Column("endpoint", sa.Text(), nullable=False),
            sa.Column("endpoint_hash", sa.String(length=64), nullable=False),
            sa.Column("p256dh", sa.Text(), nullable=False),
            sa.Column("auth_secret", sa.Text(), nullable=False),
            sa.Column("device_label", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("endpoint_hash", name="uq_push_subscriptions_endpoint_hash"),
        )
        for column in ("tenant_id", "user_id", "session_id", "endpoint_hash", "created_at", "last_seen_at", "revoked_at"):
            op.create_index(f"ix_push_subscriptions_{column}", "push_subscriptions", [column])

    if "push_notifications" not in tables:
        op.create_table(
            "push_notifications",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=True),
            sa.Column("category", sa.String(length=40), nullable=False),
            sa.Column("severity", sa.String(length=20), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("url_path", sa.String(length=255), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        )
        for column in ("tenant_id", "user_id", "category", "severity", "created_at", "delivered_at"):
            op.create_index(f"ix_push_notifications_{column}", "push_notifications", [column])

    if bind.dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            op.execute(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"')
            op.execute(
                f"""CREATE POLICY beacon_tenant_isolation ON "{table}"
                USING (tenant_id = current_setting('app.tenant_id', true))
                WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"""
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for table in TENANT_TABLES:
        if table in tables:
            if bind.dialect.name == "postgresql":
                op.execute(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"')
            op.drop_table(table)
