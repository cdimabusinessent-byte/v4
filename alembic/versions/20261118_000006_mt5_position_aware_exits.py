"""Add explicit MT5 position tickets to queued exit jobs.

Revision ID: 20261118_000006
Revises: 20261118_000005
Create Date: 2026-11-18 00:00:06
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261118_000006"
down_revision = "20261118_000005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "mt5_execution_jobs" not in set(inspector.get_table_names()):
        return
    columns = {column["name"]: column for column in inspector.get_columns("mt5_execution_jobs")}
    indexes = {index["name"] for index in inspector.get_indexes("mt5_execution_jobs") if index.get("name")}
    with op.batch_alter_table("mt5_execution_jobs") as batch_op:
        if "position_ticket" not in columns:
            batch_op.add_column(sa.Column("position_ticket", sa.BigInteger(), nullable=True))
        action_type = columns.get("action", {}).get("type")
        if action_type is not None and getattr(action_type, "length", 0) != 20:
            batch_op.alter_column("action", existing_type=action_type, type_=sa.String(length=20), existing_nullable=False)
        if "ix_mt5_execution_jobs_position_ticket" not in indexes:
            batch_op.create_index("ix_mt5_execution_jobs_position_ticket", ["position_ticket"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "mt5_execution_jobs" not in set(inspector.get_table_names()):
        return
    columns = {column["name"]: column for column in inspector.get_columns("mt5_execution_jobs")}
    indexes = {index["name"] for index in inspector.get_indexes("mt5_execution_jobs") if index.get("name")}
    with op.batch_alter_table("mt5_execution_jobs") as batch_op:
        if "ix_mt5_execution_jobs_position_ticket" in indexes:
            batch_op.drop_index("ix_mt5_execution_jobs_position_ticket")
        if "position_ticket" in columns:
            batch_op.drop_column("position_ticket")
        action_type = columns.get("action", {}).get("type")
        if action_type is not None:
            batch_op.alter_column("action", existing_type=action_type, type_=sa.String(length=8), existing_nullable=False)
