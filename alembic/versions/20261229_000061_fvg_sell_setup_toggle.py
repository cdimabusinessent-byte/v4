"""Add the per-tenant FVG sell setup toggle.

Revision ID: 20261229_000061_fvg_sell_setup_toggle
Revises: 20261227_000060_strategy_intelligence_mode
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229_000061_fvg_sell_setup_toggle"
down_revision = "20261227_000060_strategy_intelligence_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tenant_runtime_state",
        sa.Column(
            "fvg_sell_setup_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("tenant_runtime_state", "fvg_sell_setup_enabled")
