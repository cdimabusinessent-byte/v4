"""Link queued broker jobs to durable position-management transitions."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_000015"
down_revision = "20261202_000014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("mt5_execution_jobs")}
    with op.batch_alter_table("mt5_execution_jobs") as batch:
        if "management_state_id" not in columns:
            batch.add_column(sa.Column("management_state_id", sa.Integer(), nullable=True))
        if "management_expected_version" not in columns:
            batch.add_column(sa.Column("management_expected_version", sa.Integer(), nullable=True))
        if "management_action" not in columns:
            batch.add_column(sa.Column("management_action", sa.String(32), nullable=True))
    indexes = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes("mt5_execution_jobs")}
    if "ix_mt5_execution_jobs_management_state_id" not in indexes:
        op.create_index("ix_mt5_execution_jobs_management_state_id", "mt5_execution_jobs", ["management_state_id"])
    if "ix_mt5_execution_jobs_management_action" not in indexes:
        op.create_index("ix_mt5_execution_jobs_management_action", "mt5_execution_jobs", ["management_action"])


def downgrade() -> None:
    with op.batch_alter_table("mt5_execution_jobs") as batch:
        batch.drop_column("management_action")
        batch.drop_column("management_expected_version")
        batch.drop_column("management_state_id")
