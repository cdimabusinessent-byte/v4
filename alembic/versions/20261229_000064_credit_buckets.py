"""Add credit buckets, transactions, and top-up packs (C2).

Revision ID: 20261229_000064_credit_buckets
Revises: 20261229_000063_ai_course_progress
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261229_000064_credit_buckets"
down_revision = "20261229_000063_ai_course_progress"
branch_labels = None
depends_on = None

TENANT_TABLES = ("credit_buckets", "credit_transactions", "credit_packs")

MONTHLY_CREDITS = {"PAPER": 100, "TRADER": 1000, "DESK": 6000, "ENTERPRISE": 0}
SHARES = {"trading": 0.40, "companion": 0.30, "learning": 0.20, "research": 0.10}
BUCKETS = ("trading", "companion", "learning", "research")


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


def _base_credits(plan_code: str) -> dict[str, int]:
    total = MONTHLY_CREDITS.get((plan_code or "PAPER").strip().upper(), 100)
    result = {bucket: int(total * SHARES[bucket]) for bucket in BUCKETS}
    result["trading"] += total - sum(result.values())
    return result


def upgrade() -> None:
    if not _table_exists("credit_buckets"):
        op.create_table(
            "credit_buckets",
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("bucket", sa.String(length=20), nullable=False),
            sa.Column("balance", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("tenant_id", "bucket", name="pk_credit_buckets"),
        )
        op.create_index("ix_credit_buckets_tenant_id", "credit_buckets", ["tenant_id"])
        op.create_index("ix_credit_buckets_bucket", "credit_buckets", ["bucket"])

    if not _table_exists("credit_transactions"):
        op.create_table(
            "credit_transactions",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("bucket", sa.String(length=20), nullable=False),
            sa.Column("amount", sa.Integer(), nullable=False),
            sa.Column("reason", sa.String(length=80), nullable=False),
            sa.Column("ref_id", sa.String(length=120), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_credit_transactions_tenant_id", "credit_transactions", ["tenant_id"])
        op.create_index("ix_credit_transactions_created_at", "credit_transactions", ["created_at"])
        op.create_index("ix_credit_transactions_bucket", "credit_transactions", ["bucket"])

    if not _table_exists("credit_packs"):
        op.create_table(
            "credit_packs",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("pack_code", sa.String(length=20), nullable=False),
            sa.Column("bucket", sa.String(length=20), nullable=False),
            sa.Column("credits", sa.Integer(), nullable=False),
            sa.Column("price_cents", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
            sa.Column("purchased_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_credit_packs_tenant_id", "credit_packs", ["tenant_id"])
        op.create_index("ix_credit_packs_status", "credit_packs", ["status"])

    _rls()

    # Backfill base credits for existing tenants.
    bind = op.get_bind()
    tenants = bind.execute(sa.text("SELECT id FROM tenants")).fetchall()
    for (tenant_id,) in tenants:
        plan_row = bind.execute(
            sa.text("SELECT plan_code FROM tenant_entitlements WHERE tenant_id = :t"),
            {"t": tenant_id},
        ).fetchone()
        plan_code = plan_row[0] if plan_row else "PAPER"
        credits = _base_credits(plan_code)
        for bucket in BUCKETS:
            exists = bind.execute(
                sa.text(
                    "SELECT 1 FROM credit_buckets WHERE tenant_id = :t AND bucket = :b"
                ),
                {"t": tenant_id, "b": bucket},
            ).fetchone()
            if not exists:
                bind.execute(
                    sa.text(
                        "INSERT INTO credit_buckets (tenant_id, bucket, balance, updated_at) "
                        "VALUES (:t, :b, :bal, CURRENT_TIMESTAMP)"
                    ),
                    {"t": tenant_id, "b": bucket, "bal": credits[bucket]},
                )


def downgrade() -> None:
    for table in ("credit_packs", "credit_transactions", "credit_buckets"):
        if _table_exists(table):
            op.drop_table(table)
