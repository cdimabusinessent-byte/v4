"""Add global macro snapshots for the fundamental bias (plan point 1).

Revision ID: 20261217_000039_macro_snapshots
Revises: 20261215_000038_mt5_profile_verified_account
Create Date: 2026-12-17

What this migration does:

* creates ``macro_snapshots`` (one row per refresh of the free Treasury/FRED
  macro data). The table is global, not tenant-scoped, so it has no RLS policy.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261217_000039_macro_snapshots"
down_revision = "20261215_000038_mt5_profile_verified_account"
branch_labels = None
depends_on = None

INDEXES = ("as_of", "fetched_at", "expires_at")


def _table_exists() -> bool:
    return "macro_snapshots" in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if _table_exists():
        return
    op.create_table(
        "macro_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("source", sa.String(length=80), nullable=False, server_default="treasury+fred"),
        sa.Column("dxy_value", sa.Float(), nullable=True),
        sa.Column("real_yield_10y", sa.Float(), nullable=True),
        sa.Column("breakeven_10y", sa.Float(), nullable=True),
        sa.Column("cpi_yoy", sa.Float(), nullable=True),
        sa.Column("fed_funds", sa.Float(), nullable=True),
        sa.Column("fomc_next_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("macro_bias", sa.Float(), nullable=False, server_default="0"),
        sa.Column("macro_bias_allowed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("proxy_label", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("raw_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in INDEXES:
        op.create_index(f"ix_macro_snapshots_{column}", "macro_snapshots", [column])


def downgrade() -> None:
    if not _table_exists():
        return
    indexes = {
        index["name"]
        for index in sa.inspect(op.get_bind()).get_indexes("macro_snapshots")
        if index.get("name")
    }
    for column in INDEXES:
        name = f"ix_macro_snapshots_{column}"
        if name in indexes:
            op.drop_index(name, table_name="macro_snapshots")
    op.drop_table("macro_snapshots")
