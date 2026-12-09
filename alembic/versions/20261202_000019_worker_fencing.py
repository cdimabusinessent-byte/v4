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
    op.drop_column("mt5_execution_jobs", "lease_fencing_token")
    op.drop_column("mt5_execution_jobs", "claimed_by_worker_id")