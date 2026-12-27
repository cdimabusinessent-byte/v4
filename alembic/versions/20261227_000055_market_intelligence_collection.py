"""Market Intelligence collection tables (Phase 2).

Revision ID: 20261227_000055_market_intelligence_collection
Revises: 20261227_000054_market_intelligence_core
Create Date: 2026-12-27

Creates two global public-data tables:

* ``market_news`` for official feed items, deduplicated per source;
* ``economic_events`` for the manual calendar import, deduplicated per
  provider and external id.

Both tables are global. They stay outside ``RLS_TENANT_TABLES``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000055_market_intelligence_collection"
down_revision = "20261227_000054_market_intelligence_core"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("market_news"):
        op.create_table(
            "market_news",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("external_id", sa.String(length=200), nullable=False, server_default=""),
            sa.Column("url", sa.String(length=1000), nullable=False, server_default=""),
            sa.Column("title", sa.String(length=500), nullable=False),
            sa.Column("summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("currencies_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("category", sa.String(length=40), nullable=False, server_default=""),
            sa.Column("sentiment", sa.String(length=20), nullable=False, server_default="neutral"),
            sa.Column("importance", sa.String(length=20), nullable=False, server_default="medium"),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
            sa.Column("facts_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("dedupe_hash", sa.String(length=64), nullable=False),
            sa.ForeignKeyConstraint(["source_id"], ["intelligence_sources.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("source_id", "dedupe_hash", name="uq_market_news_source_hash"),
        )
        for column in ("source_id", "published_at", "collected_at", "category", "importance", "dedupe_hash"):
            op.create_index(f"ix_market_news_{column}", "market_news", [column])

    if not _table_exists("economic_events"):
        op.create_table(
            "economic_events",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("provider", sa.String(length=40), nullable=False, server_default="manual"),
            sa.Column("external_id", sa.String(length=200), nullable=False),
            sa.Column("title", sa.String(length=500), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default=""),
            sa.Column("country", sa.String(length=80), nullable=False, server_default=""),
            sa.Column("category", sa.String(length=40), nullable=False, server_default=""),
            sa.Column("importance", sa.String(length=20), nullable=False, server_default="medium"),
            sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actual", sa.Float(), nullable=True),
            sa.Column("forecast", sa.Float(), nullable=True),
            sa.Column("previous", sa.Float(), nullable=True),
            sa.Column("revised_previous", sa.Float(), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="upcoming"),
            sa.Column("source_url", sa.String(length=1000), nullable=False, server_default=""),
            sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider", "external_id", name="uq_economic_events_provider_external"),
        )
        for column in (
            "provider",
            "currency",
            "category",
            "importance",
            "scheduled_at",
            "status",
            "collected_at",
            "updated_at",
        ):
            op.create_index(f"ix_economic_events_{column}", "economic_events", [column])


def downgrade() -> None:
    for table in ("economic_events", "market_news"):
        if _table_exists(table):
            op.drop_table(table)
