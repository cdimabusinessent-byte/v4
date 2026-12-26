"""AI companion idempotency guard table.

Revision ID: 20261226_000052_ai_companion_idempotency
Revises: 20261226_000051_ai_companion_plan
Create Date: 2026-12-26

What this migration does:

* creates ``ai_idempotency_keys`` with a unique key per tenant and stored
  request key, so two concurrent requests cannot both run the model call;
* gives the table forced row-level security on PostgreSQL.

Downgrade drops the table.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261226_000052_ai_companion_idempotency"
down_revision = "20261226_000051_ai_companion_plan"
branch_labels = None
depends_on = None

TABLE = "ai_idempotency_keys"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(sa.text(f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{TABLE}"'))
        op.execute(
            sa.text(
                f"CREATE POLICY beacon_tenant_isolation ON \"{TABLE}\" "
                "USING (tenant_id = current_setting('app.tenant_id', true)) "
                "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
            sa.Column("conversation_id", sa.Integer(), nullable=True),
            sa.Column("message_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_ai_idempotency_keys_tenant_key"),
        )
        for column in ("tenant_id", "created_at", "updated_at"):
            op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])
    _rls()


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_table(TABLE)
