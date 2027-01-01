"""Add per-profile auto-trading toggle and session filter.

Revision ID: 20270104_000085_auto_trading_schedule
Revises: 20270103_000084_tenant_risk_defaults
Create Date: 2027-01-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270104_000085_auto_trading_schedule"
down_revision = "20270103_000084_tenant_risk_defaults"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("mt5_profile_risk_overrides", "tenant_risk_defaults"):
        op.add_column(table, sa.Column("auto_trading_enabled", sa.Boolean(), nullable=True))
        op.add_column(table, sa.Column("session_filter_json", sa.Text(), nullable=True))


def downgrade() -> None:
    for table in ("tenant_risk_defaults", "mt5_profile_risk_overrides"):
        op.drop_column(table, "session_filter_json")
        op.drop_column(table, "auto_trading_enabled")
