"""Add an optional intelligence mode to strategy configs.

Revision ID: 20261227_000060_strategy_intelligence_mode
Revises: 20261227_000059_global_rls_cleanup
Create Date: 2026-12-27
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000060_strategy_intelligence_mode"
down_revision = "20261227_000059_global_rls_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "strategy_configs",
        sa.Column("intelligence_mode", sa.String(40), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("strategy_configs", "intelligence_mode")
