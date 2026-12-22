"""Tag signal journals with engine/mode and add profile rollback columns.

Revision ID: 20261222_000046_signal_journal_engine_and_profile_rollback
Revises: 20261222_000045_mt5_profile_signal_engine
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261222_000046_signal_journal_engine_and_profile_rollback"
down_revision = "20261222_000045_mt5_profile_signal_engine"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    if table not in set(sa.inspect(op.get_bind()).get_table_names()):
        return True
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _column_exists("signal_journals", "signal_engine_key"):
        op.add_column("signal_journals", sa.Column("signal_engine_key", sa.String(length=32), nullable=True))
    if not _column_exists("signal_journals", "strategy_execution_mode"):
        op.add_column("signal_journals", sa.Column("strategy_execution_mode", sa.String(length=16), nullable=True))
    if not _column_exists("mt5_profiles", "previous_signal_engine_key"):
        op.add_column("mt5_profiles", sa.Column("previous_signal_engine_key", sa.String(length=32), nullable=True))
    if not _column_exists("mt5_profiles", "previous_strategy_execution_mode"):
        op.add_column("mt5_profiles", sa.Column("previous_strategy_execution_mode", sa.String(length=16), nullable=True))


def downgrade() -> None:
    if _column_exists("mt5_profiles", "previous_strategy_execution_mode"):
        op.drop_column("mt5_profiles", "previous_strategy_execution_mode")
    if _column_exists("mt5_profiles", "previous_signal_engine_key"):
        op.drop_column("mt5_profiles", "previous_signal_engine_key")
    if _column_exists("signal_journals", "strategy_execution_mode"):
        op.drop_column("signal_journals", "strategy_execution_mode")
    if _column_exists("signal_journals", "signal_engine_key"):
        op.drop_column("signal_journals", "signal_engine_key")
