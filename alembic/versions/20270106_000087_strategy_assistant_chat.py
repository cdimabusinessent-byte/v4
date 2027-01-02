"""Add strategy assistant chat history tables.

Revision ID: 20270106_000087_strategy_assistant_chat
Revises: 20270105_000086_intelligence_source_terms_approval
Create Date: 2027-01-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270106_000087_strategy_assistant_chat"
down_revision = "20270105_000086_intelligence_source_terms_approval"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"


def _rls(table: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"'))
    op.execute(
        sa.text(
            f'CREATE POLICY beacon_tenant_isolation ON "{table}" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "strategy_assistant_conversations" not in tables:
        op.create_table(
            "strategy_assistant_conversations",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("title", sa.String(length=120), nullable=False, server_default="New strategy chat"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
        )
        op.create_index(
            "ix_strategy_assistant_conversations_tenant_id",
            "strategy_assistant_conversations",
            ["tenant_id"],
        )
        op.create_index(
            "ix_strategy_assistant_conversations_user_id",
            "strategy_assistant_conversations",
            ["user_id"],
        )
        op.create_index(
            "ix_strategy_assistant_conversations_updated_at",
            "strategy_assistant_conversations",
            ["updated_at"],
        )
    _rls("strategy_assistant_conversations")

    if "strategy_assistant_messages" not in tables:
        op.create_table(
            "strategy_assistant_messages",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("conversation_id", sa.Integer(), nullable=False),
            sa.Column("role", sa.String(length=16), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("draft_json", sa.Text(), nullable=True),
            sa.Column("model", sa.String(length=120), nullable=True),
            sa.Column("error_code", sa.String(length=80), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["conversation_id"], ["strategy_assistant_conversations.id"], ondelete="CASCADE"
            ),
        )
        op.create_index(
            "ix_strategy_assistant_messages_tenant_id", "strategy_assistant_messages", ["tenant_id"]
        )
        op.create_index(
            "ix_strategy_assistant_messages_conversation_id",
            "strategy_assistant_messages",
            ["conversation_id"],
        )
        op.create_index(
            "ix_strategy_assistant_messages_created_at", "strategy_assistant_messages", ["created_at"]
        )
    _rls("strategy_assistant_messages")


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "strategy_assistant_messages" in tables:
        op.drop_table("strategy_assistant_messages")
    if "strategy_assistant_conversations" in tables:
        op.drop_table("strategy_assistant_conversations")
