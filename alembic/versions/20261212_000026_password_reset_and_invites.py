"""Add password reset tokens and registration invites (P3 lifecycle).

Revision ID: 20261212_000026_password_reset_and_invites
Revises: 20261211_000025_merge_tenant_and_labels
Create Date: 2026-12-12

Two small tables for the SaaS lifecycle (P3.3/P3.4):

* ``password_reset_tokens`` - one single-use token per password change. Only
  the SHA-256 hash is stored; the plain token goes to the user out of band.
* ``registration_invites`` - one code per new account, used at most once.

Neither table is tenant data, so neither gets a row-level security policy.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261212_000026_password_reset_and_invites"
down_revision = "20261211_000025_merge_tenant_and_labels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_password_reset_tokens_token_hash", "password_reset_tokens", ["token_hash"])
    op.create_index("ix_password_reset_tokens_expires_at", "password_reset_tokens", ["expires_at"])
    op.create_table(
        "registration_invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=128), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by_email", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash"),
    )
    op.create_index("ix_registration_invites_code_hash", "registration_invites", ["code_hash"])


def downgrade() -> None:
    op.drop_index("ix_registration_invites_code_hash", table_name="registration_invites")
    op.drop_table("registration_invites")
    op.drop_index("ix_password_reset_tokens_expires_at", table_name="password_reset_tokens")
    op.drop_index("ix_password_reset_tokens_token_hash", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
