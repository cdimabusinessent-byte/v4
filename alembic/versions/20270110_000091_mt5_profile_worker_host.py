"""Add worker_host_id to mt5_profiles for multi-host supervision.

Revision ID: 20270110_000091_mt5_profile_worker_host
Revises: 20270109_000090_html_sources_to_rss
Create Date: 2027-01-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270110_000091_mt5_profile_worker_host"
down_revision = "20270109_000090_html_sources_to_rss"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mt5_profiles",
        sa.Column("worker_host_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_mt5_profiles_worker_host_id",
        "mt5_profiles",
        ["worker_host_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_mt5_profiles_worker_host_id", table_name="mt5_profiles")
    op.drop_column("mt5_profiles", "worker_host_id")
