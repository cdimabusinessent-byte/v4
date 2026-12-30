"""Add journal tags to paper ledger entries.

Revision ID: 20261230_000071_paper_journal
Revises: 20261230_000070_referral_rewards
Create Date: 2026-12-30

Paper entry notes already exist. This adds a short comma-separated tag list
so the journal can show the most-used tag and a weekly review.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000071_paper_journal"
down_revision = "20261230_000070_referral_rewards"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {item["name"] for item in inspector.get_columns(table)}


def upgrade() -> None:
    if not _column_exists("paper_ledger_entries", "tags"):
        with op.batch_alter_table("paper_ledger_entries") as batch:
            batch.add_column(sa.Column("tags", sa.String(length=200), nullable=True))


def downgrade() -> None:
    if _column_exists("paper_ledger_entries", "tags"):
        with op.batch_alter_table("paper_ledger_entries") as batch:
            batch.drop_column("tags")
