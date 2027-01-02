"""Record RBNZ automated-access permission gate.

Revision ID: 20270108_000089_rbnz_automated_access_permission
Revises: 20270107_000088_leaderboard_entries
Create Date: 2027-01-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270108_000089_rbnz_automated_access_permission"
down_revision = "20270107_000088_leaderboard_entries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "intelligence_sources",
        sa.Column("automated_access_permission_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        sa.text("UPDATE intelligence_sources SET enabled = FALSE WHERE code = 'rbnz'")
    )


def downgrade() -> None:
    op.drop_column("intelligence_sources", "automated_access_permission_at")
