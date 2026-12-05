"""Add operational incidents and staged deployment evidence."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_000013"
down_revision = "20261202_000012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "operational_events" not in tables:
        op.create_table("operational_events", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("category", sa.String(80), nullable=False), sa.Column("severity", sa.String(20), nullable=False), sa.Column("status", sa.String(20), nullable=False), sa.Column("message", sa.Text(), nullable=False), sa.Column("details_json", sa.Text(), nullable=False), sa.Column("actor", sa.String(128), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
        for column in ("category", "severity", "status", "actor", "created_at", "resolved_at"):
            op.create_index(f"ix_operational_events_{column}", "operational_events", [column])
    if "deployment_evidence" not in tables:
        op.create_table("deployment_evidence", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("stage", sa.String(40), nullable=False), sa.Column("status", sa.String(20), nullable=False), sa.Column("evidence_hash", sa.String(64), nullable=False), sa.Column("details_json", sa.Text(), nullable=False), sa.Column("actor", sa.String(128), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
        for column in ("stage", "status", "evidence_hash", "actor", "created_at"):
            op.create_index(f"ix_deployment_evidence_{column}", "deployment_evidence", [column])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "deployment_evidence" in tables:
        op.drop_table("deployment_evidence")
    if "operational_events" in tables:
        op.drop_table("operational_events")
