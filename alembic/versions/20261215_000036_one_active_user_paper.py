"""One active user paper strategy config per tenant (item 14 correction).

Revision ID: 20261215_000036_one_active_user_paper
Revises: 20261215_000035_paper_ledger
Create Date: 2026-12-15

What this migration does:

* keeps only the newest active ``user_paper`` config active per tenant
  (``updated_at`` newest first, then ``id`` newest first);
* adds the partial unique index
  ``uq_strategy_configs_one_active_user_paper_per_tenant`` on ``tenant_id``
  where ``track = 'user_paper' AND status = 'active'``.

The Beacon default track is not changed. It already has its own one-active
partial unique index from ``000034``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_000036_one_active_user_paper"
down_revision = "20261215_000035_paper_ledger"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_strategy_configs_one_active_user_paper_per_tenant"


def _index_exists() -> bool:
    indexes = sa.inspect(op.get_bind()).get_indexes("strategy_configs")
    return any(index.get("name") == INDEX_NAME for index in indexes)


def upgrade() -> None:
    bind = op.get_bind()
    # Keep only the newest active user paper config per tenant. Old rows stay
    # saved as inactive, so their paper ledger history is not lost.
    bind.execute(
        sa.text(
            """
            UPDATE strategy_configs
            SET status = 'inactive', updated_at = CURRENT_TIMESTAMP
            WHERE track = 'user_paper'
              AND status = 'active'
              AND id NOT IN (
                  SELECT id FROM (
                      SELECT id,
                             ROW_NUMBER() OVER (
                                 PARTITION BY tenant_id
                                 ORDER BY updated_at DESC, id DESC
                             ) AS rn
                      FROM strategy_configs
                      WHERE track = 'user_paper' AND status = 'active'
                  ) AS ranked
                  WHERE rn = 1
              )
            """
        )
    )
    if not _index_exists():
        op.create_index(
            INDEX_NAME,
            "strategy_configs",
            ["tenant_id"],
            unique=True,
            postgresql_where=sa.text("track = 'user_paper' AND status = 'active'"),
            sqlite_where=sa.text("track = 'user_paper' AND status = 'active'"),
        )


def downgrade() -> None:
    if _index_exists():
        op.drop_index(INDEX_NAME, table_name="strategy_configs")
