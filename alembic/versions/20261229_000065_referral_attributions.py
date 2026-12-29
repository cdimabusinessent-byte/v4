"""Add referral codes and attributions (credit referral confirmation path).

Revision ID: 20261229_000065_referral_attributions
Revises: 20261229_000064_credit_buckets
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229_000065_referral_attributions"
down_revision = "20261229_000064_credit_buckets"
branch_labels = None
depends_on = None


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists("referral_codes"):
        op.create_table(
            "referral_codes",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("code", sa.String(length=40), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("code", name="uq_referral_code_code"),
        )
        op.create_index("ix_referral_codes_tenant_id", "referral_codes", ["tenant_id"])
        op.create_index("ix_referral_codes_code", "referral_codes", ["code"])

    if not _table_exists("referral_attributions"):
        op.create_table(
            "referral_attributions",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("referrer_tenant_id", sa.String(length=36), nullable=False),
            sa.Column("referrer_user_id", sa.Integer(), nullable=True),
            sa.Column("referred_tenant_id", sa.String(length=36), nullable=False),
            sa.Column("referred_user_id", sa.Integer(), nullable=True),
            sa.Column("code", sa.String(length=40), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("first_invoice_id", sa.String(length=160), nullable=True),
            sa.Column("signed_up_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("rejected_reason", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["referrer_tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["referred_tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["referrer_user_id"], ["app_users.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["referred_user_id"], ["app_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("referred_tenant_id", "referred_user_id", name="uq_referral_attribution_referred"),
            sa.UniqueConstraint("first_invoice_id", name="uq_referral_attribution_invoice"),
        )
        op.create_index("ix_referral_attributions_referrer_tenant_id", "referral_attributions", ["referrer_tenant_id"])
        op.create_index("ix_referral_attributions_referred_tenant_id", "referral_attributions", ["referred_tenant_id"])
        op.create_index("ix_referral_attributions_code", "referral_attributions", ["code"])


def downgrade() -> None:
    for table in ("referral_attributions", "referral_codes"):
        if _table_exists(table):
            op.drop_table(table)
