"""Market Intelligence analysis tables (Phase 3).

Revision ID: 20261227_000056_market_intelligence_analysis
Revises: 20261227_000055_market_intelligence_collection
Create Date: 2026-12-27

Creates two global public-data tables:

* ``currency_strength_snapshots`` for one strength result per refresh and
  timeframe;
* ``market_anomalies`` for detected anomalies, deduplicated by
  ``(symbol, timeframe, kind, bucket)``.

Both tables are global. They stay outside ``RLS_TENANT_TABLES``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000056_market_intelligence_analysis"
down_revision = "20261227_000055_market_intelligence_collection"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("currency_strength_snapshots"):
        op.create_table(
            "currency_strength_snapshots",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
            sa.Column("timeframe", sa.String(length=8), nullable=False, server_default="H1"),
            sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("as_of", "timeframe", "created_at"):
            op.create_index(f"ix_currency_strength_snapshots_{column}", "currency_strength_snapshots", [column])

    if not _table_exists("market_anomalies"):
        op.create_table(
            "market_anomalies",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("symbol", sa.String(length=40), nullable=False),
            sa.Column("timeframe", sa.String(length=8), nullable=False, server_default="H1"),
            sa.Column("kind", sa.String(length=40), nullable=False),
            sa.Column("severity", sa.String(length=20), nullable=False, server_default="low"),
            sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
            sa.Column("measurements_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("bucket", sa.String(length=40), nullable=False, server_default=""),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("symbol", "timeframe", "kind", "bucket", name="uq_market_anomalies_key"),
        )
        for column in ("detected_at", "symbol", "timeframe", "kind", "severity", "expires_at"):
            op.create_index(f"ix_market_anomalies_{column}", "market_anomalies", [column])


def downgrade() -> None:
    for table in ("market_anomalies", "currency_strength_snapshots"):
        if _table_exists(table):
            op.drop_table(table)
