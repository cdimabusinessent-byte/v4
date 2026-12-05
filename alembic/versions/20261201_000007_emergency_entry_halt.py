"""Add durable emergency entry halt state and audit events.

Revision ID: 20261201_000007
Revises: 20261118_000006
Create Date: 2026-12-01 00:00:07
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261201_000007"
down_revision = "20261118_000006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "risk_control_state" not in tables:
        op.create_table(
            "risk_control_state",
            sa.Column("scope", sa.String(length=80), primary_key=True),
            sa.Column("emergency_stop_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("changed_by", sa.String(length=128), nullable=False),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_risk_control_state_emergency_stop_enabled", "risk_control_state", ["emergency_stop_enabled"])
        op.create_index("ix_risk_control_state_activated_at", "risk_control_state", ["activated_at"])
        op.create_index("ix_risk_control_state_changed_at", "risk_control_state", ["changed_at"])

    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "risk_control_events" not in tables:
        op.create_table(
            "risk_control_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("scope", sa.String(length=80), nullable=False),
            sa.Column("control_name", sa.String(length=80), nullable=False),
            sa.Column("previous_enabled", sa.Boolean(), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("changed_by", sa.String(length=128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_risk_control_events_scope", "risk_control_events", ["scope"])
        op.create_index("ix_risk_control_events_control_name", "risk_control_events", ["control_name"])
        op.create_index("ix_risk_control_events_enabled", "risk_control_events", ["enabled"])
        op.create_index("ix_risk_control_events_changed_by", "risk_control_events", ["changed_by"])
        op.create_index("ix_risk_control_events_created_at", "risk_control_events", ["created_at"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "risk_control_events" in tables:
        op.drop_table("risk_control_events")
    if "risk_control_state" in tables:
        op.drop_table("risk_control_state")
