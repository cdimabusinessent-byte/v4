"""AI Companion tables (docs/AI_COMPANION_PLAN.md, Phase A).

Revision ID: 20261226_000050_ai_companion
Revises: 20261223_000049_mt5_profile_single_strategy
Create Date: 2026-12-26

What this migration does:

* creates six tenant-owned tables: ``ai_conversations``, ``ai_messages``,
  ``ai_user_preferences``, ``ai_usage_records``, ``ai_learning_progress``
  and ``ai_quiz_results``;
* gives every table a forced row-level security policy on PostgreSQL.

No trading table changes. No existing row changes.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261226_000050_ai_companion"
down_revision = "20261223_000049_mt5_profile_single_strategy"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "ai_conversations",
    "ai_messages",
    "ai_user_preferences",
    "ai_usage_records",
    "ai_learning_progress",
    "ai_quiz_results",
)


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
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


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _updated_at(*, nullable: bool = False) -> sa.Column:
    return sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now(),
    )


def upgrade() -> None:
    if not _table_exists("ai_conversations"):
        op.create_table(
            "ai_conversations",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("title", sa.String(length=120), nullable=False, server_default="New conversation"),
            sa.Column("mode", sa.String(length=20), nullable=False, server_default="advice"),
            sa.Column("personality", sa.String(length=20), nullable=False, server_default="mentor"),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("summary_updated_at", sa.DateTime(timezone=True), nullable=True),
            _created_at(),
            _updated_at(),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("tenant_id", "user_id", "mode", "created_at", "updated_at", "archived_at"):
            op.create_index(f"ix_ai_conversations_{column}", "ai_conversations", [column])

    if not _table_exists("ai_messages"):
        op.create_table(
            "ai_messages",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("conversation_id", sa.Integer(), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("mode", sa.String(length=20), nullable=False, server_default="advice"),
            sa.Column("model", sa.String(length=120), nullable=True),
            sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tools_used_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("sources_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("error_code", sa.String(length=80), nullable=True),
            _created_at(),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["conversation_id"], ["ai_conversations.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("tenant_id", "conversation_id", "role", "created_at"):
            op.create_index(f"ix_ai_messages_{column}", "ai_messages", [column])

    if not _table_exists("ai_user_preferences"):
        op.create_table(
            "ai_user_preferences",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("personality", sa.String(length=20), nullable=False, server_default="mentor"),
            sa.Column("knowledge_level", sa.String(length=20), nullable=False, server_default="beginner"),
            sa.Column("proactive_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("proactive_kinds_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("daily_message_limit_override", sa.Integer(), nullable=True),
            _updated_at(),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_ai_user_preferences_tenant_user"),
        )
        for column in ("tenant_id", "user_id", "updated_at"):
            op.create_index(f"ix_ai_user_preferences_{column}", "ai_user_preferences", [column])

    if not _table_exists("ai_usage_records"):
        op.create_table(
            "ai_usage_records",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("period_day", sa.Date(), nullable=False),
            sa.Column("period_month", sa.String(length=7), nullable=False),
            sa.Column("messages", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("failed_requests", sa.Integer(), nullable=False, server_default="0"),
            _created_at(),
            _updated_at(),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "user_id", "period_day", name="uq_ai_usage_records_day"),
        )
        for column in ("tenant_id", "user_id", "period_day", "period_month", "created_at", "updated_at"):
            op.create_index(f"ix_ai_usage_records_{column}", "ai_usage_records", [column])

    if not _table_exists("ai_learning_progress"):
        op.create_table(
            "ai_learning_progress",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("topic", sa.String(length=80), nullable=False),
            sa.Column("level", sa.String(length=20), nullable=False, server_default="beginner"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("correct", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "user_id", "topic", name="uq_ai_learning_progress_topic"),
        )
        for column in ("tenant_id", "user_id", "topic", "last_seen_at"):
            op.create_index(f"ix_ai_learning_progress_{column}", "ai_learning_progress", [column])

    if not _table_exists("ai_quiz_results"):
        op.create_table(
            "ai_quiz_results",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("topic", sa.String(length=80), nullable=False),
            sa.Column("question_id", sa.String(length=80), nullable=False),
            sa.Column("chosen", sa.String(length=80), nullable=False),
            sa.Column("correct", sa.Boolean(), nullable=False, server_default=sa.false()),
            _created_at(),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("tenant_id", "user_id", "topic", "correct", "created_at"):
            op.create_index(f"ix_ai_quiz_results_{column}", "ai_quiz_results", [column])

    _rls()


def downgrade() -> None:
    for table in (
        "ai_quiz_results",
        "ai_learning_progress",
        "ai_usage_records",
        "ai_user_preferences",
        "ai_messages",
        "ai_conversations",
    ):
        if _table_exists(table):
            op.drop_table(table)
