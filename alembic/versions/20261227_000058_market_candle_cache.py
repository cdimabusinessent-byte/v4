"""Shared candle cache table (Phase 4).

Revision ID: 20261227_000058_market_candle_cache
Revises: 20261227_000057_market_intelligence_event_study
Create Date: 2026-12-27

Creates one global table. The MT5 worker writes the newest candle series and
the web process reads it, so the intelligence analysis needs no broker session
of its own. It is public data and stays outside ``RLS_TENANT_TABLES``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000058_market_candle_cache"
down_revision = "20261227_000057_market_intelligence_event_study"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists("market_candle_cache"):
        return
    op.create_table(
        "market_candle_cache",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("symbol", sa.String(length=40), nullable=False),
        sa.Column("interval", sa.String(length=8), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False, server_default=""),
        sa.Column("bars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("first_candle_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_candle_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("symbol", "interval", name="uq_market_candle_cache_key"),
    )
    for column in ("symbol", "interval", "as_of", "updated_at"):
        op.create_index(f"ix_market_candle_cache_{column}", "market_candle_cache", [column])


def downgrade() -> None:
    if _table_exists("market_candle_cache"):
        op.drop_table("market_candle_cache")
