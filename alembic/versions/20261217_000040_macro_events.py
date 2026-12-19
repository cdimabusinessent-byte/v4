"""Add global macro_events for the news stand-aside calendar (plan point 6).

Revision ID: 20261217_000040_macro_events
Revises: 20261217_000039_macro_snapshots
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261217_000040_macro_events"
down_revision = "20261217_000039_macro_snapshots"
branch_labels = None
depends_on = None


def _table_exists() -> bool:
    return "macro_events" in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists():
        return
    op.create_table(
        "macro_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(length=20), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False, server_default="static"),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_macro_events_event_type", "macro_events", ["event_type"])
    op.create_index("ix_macro_events_event_time", "macro_events", ["event_time"])


def downgrade() -> None:
    if not _table_exists():
        return
    op.drop_index("ix_macro_events_event_time", table_name="macro_events")
    op.drop_index("ix_macro_events_event_type", table_name="macro_events")
    op.drop_table("macro_events")
