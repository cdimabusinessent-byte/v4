"""Add worker fencing columns to mt5_execution_jobs

Revision ID: 20261202_000019_worker_fencing
Revises: 20261202_000018_tenant_integrity
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20261202_000019_worker_fencing"
down_revision = "20261202_000018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add claimed_by_worker_id and lease_fencing_token to mt5_execution_jobs
    op.add_column(
        "mt5_execution_jobs",
        sa.Column("claimed_by_worker_id", sa.String(100), nullable=True, index=True),
    )
    op.add_column(
        "mt5_execution_jobs",
        sa.Column("lease_fencing_token", sa.Integer, nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table = "mt5_execution_jobs"
    if table not in set(inspector.get_table_names()):
        return
    # SQLite refuses to drop a column that is still indexed; drop the index
    # created by the upgrade first (PostgreSQL tolerates this too).
    for item in inspector.get_indexes(table):
        if item.get("column_names") == ["claimed_by_worker_id"] and item.get("name"):
            op.drop_index(item["name"], table_name=table)
    columns = {column["name"] for column in inspector.get_columns(table)}
    if "lease_fencing_token" in columns:
        op.drop_column(table, "lease_fencing_token")
    if "claimed_by_worker_id" in columns:
        op.drop_column(table, "claimed_by_worker_id")