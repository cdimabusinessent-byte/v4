"""Add deduplication fields to alert rules.

Revision ID: 20261230_000073_alert_rule_dedup
Revises: 20261230_000072_alert_builder
Create Date: 2026-12-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000073_alert_rule_dedup"
down_revision = "20261230_000072_alert_builder"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return False
    return column in {item["name"] for item in inspector.get_columns(table)}


def upgrade() -> None:
    if not _column_exists("alert_rules", "cooldown_minutes"):
        with op.batch_alter_table("alert_rules") as batch:
            batch.add_column(sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="60"))
    if not _column_exists("alert_rules", "last_triggered_at"):
        with op.batch_alter_table("alert_rules") as batch:
            batch.add_column(sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    if _column_exists("alert_rules", "last_triggered_at"):
        with op.batch_alter_table("alert_rules") as batch:
            batch.drop_column("last_triggered_at")
    if _column_exists("alert_rules", "cooldown_minutes"):
        with op.batch_alter_table("alert_rules") as batch:
            batch.drop_column("cooldown_minutes")
