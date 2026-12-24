"""Add single strategy name to mt5_profiles.

Revision ID: 20261223_000049_mt5_profile_single_strategy
Revises: 20261222_000046_signal_journal_engine_and_profile_rollback
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261223_000049_mt5_profile_single_strategy"
down_revision = "20261222_000048_tenant_favorite_symbols"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return True
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _column_exists("mt5_profiles", "single_strategy_name"):
        op.add_column("mt5_profiles", sa.Column("single_strategy_name", sa.String(length=64), nullable=True))
    if not _column_exists("mt5_profiles", "previous_single_strategy_name"):
        op.add_column("mt5_profiles", sa.Column("previous_single_strategy_name", sa.String(length=64), nullable=True))


def downgrade() -> None:
    if _column_exists("mt5_profiles", "previous_single_strategy_name"):
        op.drop_column("mt5_profiles", "previous_single_strategy_name")
    if _column_exists("mt5_profiles", "single_strategy_name"):
        op.drop_column("mt5_profiles", "single_strategy_name")
