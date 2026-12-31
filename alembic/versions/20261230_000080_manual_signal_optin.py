"""Add manual signal ticket tenant opt-in.

Revision ID: 20261230_000080_manual_signal_optin
Revises: 20261230_000079_external_signal_tickets
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000080_manual_signal_optin"
down_revision = "20261230_000079_external_signal_tickets"
branch_labels = None
depends_on = None


def _column_exists() -> bool:
    inspector = sa.inspect(op.get_bind())
    if "tenant_runtime_state" not in inspector.get_table_names():
        return False
    return "manual_signal_enabled" in {item["name"] for item in inspector.get_columns("tenant_runtime_state")}


def upgrade() -> None:
    if not _column_exists():
        with op.batch_alter_table("tenant_runtime_state") as batch:
            batch.add_column(sa.Column("manual_signal_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    if _column_exists():
        with op.batch_alter_table("tenant_runtime_state") as batch:
            batch.drop_column("manual_signal_enabled")
