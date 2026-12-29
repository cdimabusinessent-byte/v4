"""Store the MT5 terminal AutoTrading state on a profile.

Revision ID: 20261229_000062_mt5_profile_algo_trading
Revises: 20261229_000061_fvg_sell_setup_toggle
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229_000062_mt5_profile_algo_trading"
down_revision = "20261229_000061_fvg_sell_setup_toggle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mt5_profiles",
        sa.Column("algo_trading_enabled", sa.Boolean(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("mt5_profiles", "algo_trading_enabled")
