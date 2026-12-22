"""Add favorite symbols to tenant runtime state.

Revision ID: 20261222_000048_tenant_favorite_symbols
Revises: 20261222_000047_api_key_scopes
Create Date: 2026-12-22

Adds ``favorite_symbols_json`` (a JSON text list) to
``tenant_runtime_state``. Existing rows get ``[]``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_000048_tenant_favorite_symbols"
down_revision = "20261222_000047_api_key_scopes"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return False
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _column_exists("tenant_runtime_state", "favorite_symbols_json"):
        op.add_column(
            "tenant_runtime_state",
            sa.Column("favorite_symbols_json", sa.Text(), nullable=False, server_default="[]"),
        )


def downgrade() -> None:
    if _column_exists("tenant_runtime_state", "favorite_symbols_json"):
        op.drop_column("tenant_runtime_state", "favorite_symbols_json")
