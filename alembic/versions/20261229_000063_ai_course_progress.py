"""Add tenant-owned AI course progress (forex course step 2).

Revision ID: 20261229_000063_ai_course_progress
Revises: 20261229_000062_mt5_profile_algo_trading
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229_000063_ai_course_progress"
down_revision = "20261229_000062_mt5_profile_algo_trading"
branch_labels = None
depends_on = None

TENANT_TABLES = ("ai_course_progress",)


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"'))
        op.execute(
            sa.text(
                f"CREATE POLICY beacon_tenant_isolation ON \"{table}\" "
                "USING (tenant_id = current_setting('app.tenant_id', true)) "
                "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )


def upgrade() -> None:
    if not _table_exists("ai_course_progress"):
        op.create_table(
            "ai_course_progress",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("course_id", sa.String(length=80), nullable=False),
            sa.Column("module_id", sa.String(length=80), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="not_started"),
            sa.Column("current_lesson_id", sa.String(length=80), nullable=True),
            sa.Column("best_score", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_viewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id",
                "user_id",
                "course_id",
                "module_id",
                name="uq_ai_course_progress_tenant_user_course_module",
            ),
        )
        for column in (
            "tenant_id",
            "user_id",
            "course_id",
            "module_id",
            "status",
            "last_viewed_at",
            "created_at",
            "updated_at",
        ):
            op.create_index(f"ix_ai_course_progress_{column}", "ai_course_progress", [column])

    _rls()


def downgrade() -> None:
    if _table_exists("ai_course_progress"):
        op.drop_table("ai_course_progress")
