"""Add durable alerts, restore drills, and secret-rotation evidence."""

from alembic import op
import sqlalchemy as sa

revision = "20261202_000016"
down_revision = "20261202_000015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "alert_deliveries" not in tables:
        op.create_table(
            "alert_deliveries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("event_id", sa.Integer(), sa.ForeignKey("operational_events.id"), nullable=True),
            sa.Column("channel", sa.String(32), nullable=False),
            sa.Column("destination_hash", sa.String(64), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        )
        for column in ("event_id", "channel", "status", "created_at"):
            op.create_index(f"ix_alert_deliveries_{column}", "alert_deliveries", [column])
    if "restore_drill_records" not in tables:
        op.create_table(
            "restore_drill_records",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("source_fingerprint", sa.String(64), nullable=False),
            sa.Column("backup_fingerprint", sa.String(64), nullable=False),
            sa.Column("source_tables", sa.Integer(), nullable=False),
            sa.Column("restored_tables", sa.Integer(), nullable=False),
            sa.Column("details_json", sa.Text(), nullable=False),
            sa.Column("actor", sa.String(128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        for column in ("status", "actor", "created_at"):
            op.create_index(f"ix_restore_drill_records_{column}", "restore_drill_records", [column])
    if "secret_rotation_records" not in tables:
        op.create_table(
            "secret_rotation_records",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("secret_name", sa.String(80), nullable=False),
            sa.Column("previous_fingerprint", sa.String(64), nullable=False),
            sa.Column("new_fingerprint", sa.String(64), nullable=False),
            sa.Column("evidence_reference", sa.String(255), nullable=False),
            sa.Column("actor", sa.String(128), nullable=False),
            sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=False),
        )
        for column in ("secret_name", "actor", "rotated_at"):
            op.create_index(f"ix_secret_rotation_records_{column}", "secret_rotation_records", [column])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    for table in ("secret_rotation_records", "restore_drill_records", "alert_deliveries"):
        if table in tables:
            op.drop_table(table)
