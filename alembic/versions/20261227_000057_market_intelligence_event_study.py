"""Historical event reaction table (Phase 4).

Revision ID: 20261227_000057_market_intelligence_event_study
Revises: 20261227_000056_market_intelligence_analysis
Create Date: 2026-12-27

Creates one global table for measured event reactions. It is public data, so
it stays outside ``RLS_TENANT_TABLES``. The unique key lets a rerun update a
row instead of adding a duplicate.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000057_market_intelligence_event_study"
down_revision = "20261227_000056_market_intelligence_analysis"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists("historical_event_reactions"):
        return
    op.create_table(
        "historical_event_reactions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=40), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False),
        sa.Column("price_before", sa.Float(), nullable=True),
        sa.Column("price_after", sa.Float(), nullable=True),
        sa.Column("mfe", sa.Float(), nullable=True),
        sa.Column("mae", sa.Float(), nullable=True),
        sa.Column("volatility_before", sa.Float(), nullable=True),
        sa.Column("volatility_after", sa.Float(), nullable=True),
        sa.Column("overlapping", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["event_id"], ["economic_events.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "symbol", "window_minutes", name="uq_historical_event_reactions_key"),
    )
    for column in ("event_id", "symbol", "window_minutes", "overlapping", "as_of", "computed_at"):
        op.create_index(f"ix_historical_event_reactions_{column}", "historical_event_reactions", [column])


def downgrade() -> None:
    if _table_exists("historical_event_reactions"):
        op.drop_table("historical_event_reactions")
