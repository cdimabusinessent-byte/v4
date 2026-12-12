"""Record when the stop and the target were first observed.

Revision ID: 20261210_000024_position_level_observations
Revises: 20261210_000023_strategy_outcome_labels
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261210_000024_position_level_observations"
down_revision = "20261210_000023_strategy_outcome_labels"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    ("lowest_price", sa.Float()),
    ("target_reached_at", sa.DateTime(timezone=True)),
    ("stop_reached_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "position_management_state" not in set(inspector.get_table_names()):
        return
    existing = {column["name"] for column in inspector.get_columns("position_management_state")}
    for name, column_type in NEW_COLUMNS:
        if name not in existing:
            op.add_column("position_management_state", sa.Column(name, column_type, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "position_management_state" not in set(inspector.get_table_names()):
        return
    existing = {column["name"] for column in inspector.get_columns("position_management_state")}
    for name, _column_type in reversed(NEW_COLUMNS):
        if name in existing:
            with op.batch_alter_table("position_management_state") as batch_op:
                batch_op.drop_column(name)
