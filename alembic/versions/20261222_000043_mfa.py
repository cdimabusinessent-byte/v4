"""Add MFA (TOTP) credentials and challenges.

Revision ID: 20261222_000043_mfa
Revises: 20261221_000042_ai_credentials
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261222_000043_mfa"
down_revision = "20261221_000042_ai_credentials"
branch_labels = None
depends_on = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("user_mfa_credentials"):
        op.create_table(
            "user_mfa_credentials",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False, unique=True),
            sa.Column("totp_secret", sa.Text(), nullable=True),
            sa.Column("pending_secret", sa.Text(), nullable=True),
            sa.Column("recovery_code_hashes", sa.Text(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_user_mfa_credentials_user_id", "user_mfa_credentials", ["user_id"])

    if not _table_exists("mfa_challenges"):
        op.create_table(
            "mfa_challenges",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
            sa.Column("token_hash", sa.String(length=128), nullable=False, unique=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_mfa_challenges_user_id", "mfa_challenges", ["user_id"])


def downgrade() -> None:
    if _table_exists("mfa_challenges"):
        op.drop_table("mfa_challenges")
    if _table_exists("user_mfa_credentials"):
        op.drop_table("user_mfa_credentials")
