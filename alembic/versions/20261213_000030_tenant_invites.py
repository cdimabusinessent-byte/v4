"""Add the tenant invites table (M5).

Revision ID: 20261213_000030_tenant_invites
Revises: 20261213_000029_billing_gateways
Create Date: 2026-12-13

What this migration does:

* creates ``tenant_invites``, one single-use invitation row per person a
  tenant invites, with the plain token kept out of the database (only its
  hash is stored);
* gives the new table a forced row-level security policy on PostgreSQL, so
  one tenant never sees another tenant's pending invites.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261213_000030_tenant_invites"
down_revision = "20261213_000029_billing_gateways"
branch_labels = None
depends_on = None

TENANT_TABLES = ("tenant_invites",)


def upgrade() -> None:
    op.create_table(
        "tenant_invites",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=24), nullable=False, server_default="VIEWER"),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("invited_by_user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by_user_id", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["app_users.id"]),
        sa.ForeignKeyConstraint(["accepted_by_user_id"], ["app_users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_tenant_invites_token_hash"),
    )
    op.create_index("ix_tenant_invites_tenant_id", "tenant_invites", ["tenant_id"])
    op.create_index("ix_tenant_invites_email", "tenant_invites", ["email"])
    op.create_index("ix_tenant_invites_role", "tenant_invites", ["role"])
    op.create_index("ix_tenant_invites_token_hash", "tenant_invites", ["token_hash"])
    op.create_index("ix_tenant_invites_invited_by_user_id", "tenant_invites", ["invited_by_user_id"])
    op.create_index("ix_tenant_invites_status", "tenant_invites", ["status"])
    op.create_index("ix_tenant_invites_created_at", "tenant_invites", ["created_at"])
    op.create_index("ix_tenant_invites_expires_at", "tenant_invites", ["expires_at"])
    op.create_index("ix_tenant_invites_accepted_by_user_id", "tenant_invites", ["accepted_by_user_id"])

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


def downgrade() -> None:
    op.drop_index("ix_tenant_invites_accepted_by_user_id", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_expires_at", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_created_at", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_status", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_invited_by_user_id", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_token_hash", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_role", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_email", table_name="tenant_invites")
    op.drop_index("ix_tenant_invites_tenant_id", table_name="tenant_invites")
    op.drop_table("tenant_invites")
