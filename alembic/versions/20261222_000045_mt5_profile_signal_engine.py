"""Add signal engine and strategy execution mode to mt5_profiles.

Revision ID: 20261222_000045_mt5_profile_signal_engine
Revises: 20261222_000044_signal_journals
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_000045_mt5_profile_signal_engine"
down_revision = "20261222_000044_signal_journals"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return True
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _column_exists("mt5_profiles", "signal_engine_key"):
        op.add_column("mt5_profiles", sa.Column("signal_engine_key", sa.String(length=32), nullable=False, server_default="v2"))
    if not _column_exists("mt5_profiles", "strategy_execution_mode"):
        op.add_column("mt5_profiles", sa.Column("strategy_execution_mode", sa.String(length=16), nullable=False, server_default="all"))


def downgrade() -> None:
    if _column_exists("mt5_profiles", "strategy_execution_mode"):
        op.drop_column("mt5_profiles", "strategy_execution_mode")
    if _column_exists("mt5_profiles", "signal_engine_key"):
        op.drop_column("mt5_profiles", "signal_engine_key")
