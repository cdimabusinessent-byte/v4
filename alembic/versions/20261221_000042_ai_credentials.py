"""Add tenant-scoped AI credentials (BYOK for news bias).

Revision ID: 20261221_000042_ai_credentials
Revises: 20261220_000041_trade_signal_engine_fields
Create Date: 2026-12-21

What this migration does:

* creates ``ai_credentials`` (one encrypted AI key per tenant);
* gives the table a forced row-level security policy on PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261221_000042_ai_credentials"
down_revision = "20261220_000041_trade_signal_engine_fields"
branch_labels = None
depends_on = None


def _table_exists() -> bool:
    return "ai_credentials" in set(sa.inspect(op.get_bind()).get_table_names())


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text('ALTER TABLE "ai_credentials" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text('ALTER TABLE "ai_credentials" FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "ai_credentials"'))
        op.execute(
            sa.text(
                'CREATE POLICY beacon_tenant_isolation ON "ai_credentials" '
                "USING (tenant_id = current_setting('app.tenant_id', true)) "
                "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )


def upgrade() -> None:
    if _table_exists():
        return
    op.create_table(
        "ai_credentials",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False, server_default=""),
        sa.Column("model_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("api_url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", name="uq_ai_credentials_tenant"),
    )
    op.create_index("ix_ai_credentials_tenant_id", "ai_credentials", ["tenant_id"])
    _rls()


def downgrade() -> None:
    if not _table_exists():
        return
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "ai_credentials"'))
    op.drop_index("ix_ai_credentials_tenant_id", table_name="ai_credentials")
    op.drop_table("ai_credentials")
