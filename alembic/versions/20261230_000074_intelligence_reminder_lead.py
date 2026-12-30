"""Add reminder lead time to intelligence user preferences.

Revision ID: 20261230_000074_intelligence_reminder_lead
Revises: 20261230_000073_alert_rule_dedup
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000074_intelligence_reminder_lead"
down_revision = "20261230_000073_alert_rule_dedup"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {item["name"] for item in inspector.get_columns(table)}


def upgrade() -> None:
    if not _column_exists("intelligence_user_preferences", "reminder_lead_minutes"):
        with op.batch_alter_table("intelligence_user_preferences") as batch:
            batch.add_column(
                sa.Column("reminder_lead_minutes", sa.Integer(), nullable=False, server_default="60")
            )


def downgrade() -> None:
    if _column_exists("intelligence_user_preferences", "reminder_lead_minutes"):
        with op.batch_alter_table("intelligence_user_preferences") as batch:
            batch.drop_column("reminder_lead_minutes")
