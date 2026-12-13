"""Add personal API keys and tenant notifications (M6).

Revision ID: 20261213_000031_api_keys_notifications
Revises: 20261213_000030_tenant_invites
Create Date: 2026-12-13

What this migration does:

* creates ``personal_api_keys`` (hashed keys; the plain key is never stored)
  and ``tenant_notifications`` (in-app notices for one tenant);
* gives both tables a forced row-level security policy on PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261213_000031_api_keys_notifications"
down_revision = "20261213_000030_tenant_invites"
branch_labels = None
depends_on = None

TENANT_TABLES = ("personal_api_keys", "tenant_notifications")


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
            op.execute(sa.text(f"DROP POLICY IF EXISTS beacon_tenant_isolation ON \"{table}\""))
            op.execute(
                sa.text(
                    f"CREATE POLICY beacon_tenant_isolation ON \"{table}\" "
                    "USING (tenant_id = current_setting('app.tenant_id', true)) "
                    "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
                )
            )


def upgrade() -> None:
    op.create_table(
        "personal_api_keys",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False, server_default="My key"),
        sa.Column("key_hash", sa.String(length=128), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash", name="uq_personal_api_keys_key_hash"),
    )
    op.create_table(
        "tenant_notifications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False, server_default="INFO"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for table, cols in (
        ("personal_api_keys", ("tenant_id", "user_id", "label", "key_hash", "key_prefix", "status", "created_at")),
        ("tenant_notifications", ("tenant_id", "kind", "created_at")),
    ):
        for col in cols:
            op.create_index(f"ix_{table}_{col}", table, [col])
    _rls()


def downgrade() -> None:
    for table, cols in (
        ("tenant_notifications", ("created_at", "kind", "tenant_id")),
        ("personal_api_keys", ("created_at", "status", "key_prefix", "key_hash", "label", "user_id", "tenant_id")),
    ):
        for col in cols:
            op.drop_index(f"ix_{table}_{col}", table_name=table)
    op.drop_table("tenant_notifications")
    op.drop_table("personal_api_keys")
