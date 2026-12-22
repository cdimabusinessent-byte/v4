"""Add per-key scopes to personal API keys.

Revision ID: 20261222_000047_api_key_scopes
Revises: 20261222_000046_signal_journal_engine_and_profile_rollback
Create Date: 2026-12-22

Adds ``scopes`` (a JSON text list) to ``personal_api_keys``. Existing
keys get ``[]``, so they stay read-only. There is no new table and no
RLS change. Old code ignores the column, so a code rollback is safe.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_000047_api_key_scopes"
down_revision = "20261222_000046_signal_journal_engine_and_profile_rollback"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return False
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _column_exists("personal_api_keys", "scopes"):
        op.add_column(
            "personal_api_keys",
            sa.Column("scopes", sa.Text(), nullable=False, server_default="[]"),
        )


def downgrade() -> None:
    if _column_exists("personal_api_keys", "scopes"):
        op.drop_column("personal_api_keys", "scopes")
