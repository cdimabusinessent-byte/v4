"""Add signal_engine_direction and signal_engine_confidence to trades.

Revision ID: 20261220_000041_trade_signal_engine_fields
Revises: 20261217_000040_macro_events
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20261220_000041_trade_signal_engine_fields"
down_revision = "20261217_000040_macro_events"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def _column_exists(table: str, column: str) -> bool:
    if not _table_exists(table):
        return True  # nothing to do; treat as already handled
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _table_exists("trades"):
        return
    if not _column_exists("trades", "signal_engine_direction"):
        op.add_column("trades", sa.Column("signal_engine_direction", sa.String(length=8), nullable=True))
    if not _column_exists("trades", "signal_engine_confidence"):
        op.add_column("trades", sa.Column("signal_engine_confidence", sa.Float(), nullable=True))


def downgrade() -> None:
    if not _table_exists("trades"):
        return
    if _column_exists("trades", "signal_engine_confidence"):
        op.drop_column("trades", "signal_engine_confidence")
    if _column_exists("trades", "signal_engine_direction"):
        op.drop_column("trades", "signal_engine_direction")
