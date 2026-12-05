"""Add immutable research experiment registry.

Revision ID: 20261202_000010
Revises: 20261201_000009
Create Date: 2026-12-02 00:00:10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20261202_000010"
down_revision = "20261201_000009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "research_experiments" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "research_experiments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("strategy_id", sa.String(length=80), sa.ForeignKey("strategy_registry.strategy_id"), nullable=False),
        sa.Column("evaluation_stage", sa.String(length=32), nullable=False),
        sa.Column("dataset_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("artifact_hash", sa.String(length=64), nullable=False),
        sa.Column("artifact_json", sa.Text(), nullable=False),
        sa.Column("scorecard_id", sa.Integer(), sa.ForeignKey("strategy_scorecards.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("strategy_id", "artifact_hash", name="uq_research_strategy_artifact"),
    )
    for column in ("strategy_id", "evaluation_stage", "dataset_fingerprint", "artifact_hash", "scorecard_id", "created_at"):
        op.create_index(f"ix_research_experiments_{column}", "research_experiments", [column])


def downgrade() -> None:
    if "research_experiments" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("research_experiments")
