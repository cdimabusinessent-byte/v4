"""Add per-user paper accounts and their ledger entries.

Revision ID: 20261215_000035_paper_ledger
Revises: 20261215_000034_strategy_configs
Create Date: 2026-12-15

What this migration does:

* creates ``paper_accounts`` (one simulated account per user paper strategy
  config) and ``paper_ledger_entries`` (each cash movement on an account);
* gives both tables a forced row-level security policy on PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_000035_paper_ledger"
down_revision = "20261215_000034_strategy_configs"
branch_labels = None
depends_on = None

TENANT_TABLES = ("paper_accounts", "paper_ledger_entries")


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


def upgrade() -> None:
    if not _table_exists("paper_accounts"):
        op.create_table(
            "paper_accounts",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("strategy_config_id", sa.Integer(), nullable=False),
            sa.Column("label", sa.String(length=120), nullable=False, server_default="Paper account"),
            sa.Column("currency", sa.String(length=12), nullable=False, server_default="USD"),
            sa.Column("leverage", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("initial_balance", sa.Float(), nullable=False, server_default="10000"),
            sa.Column("balance", sa.Float(), nullable=False, server_default="0"),
            sa.Column("equity", sa.Float(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["strategy_config_id"], ["strategy_configs.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("strategy_config_id", name="uq_paper_accounts_strategy_config_id"),
        )
        for column in ("tenant_id", "strategy_config_id", "status", "created_at", "updated_at"):
            op.create_index(f"ix_paper_accounts_{column}", "paper_accounts", [column])

    if not _table_exists("paper_ledger_entries"):
        op.create_table(
            "paper_ledger_entries",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("account_id", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(length=20), nullable=False),
            sa.Column("amount", sa.Float(), nullable=False),
            sa.Column("balance_after", sa.Float(), nullable=False),
            sa.Column("trade_id", sa.Integer(), nullable=True),
            sa.Column("note", sa.String(length=255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"]),
            sa.ForeignKeyConstraint(["trade_id"], ["trades.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("tenant_id", "account_id", "kind", "trade_id", "created_at"):
            op.create_index(f"ix_paper_ledger_entries_{column}", "paper_ledger_entries", [column])
    _rls()


def downgrade() -> None:
    if _table_exists("paper_ledger_entries"):
        indexes = {
            index["name"]
            for index in sa.inspect(op.get_bind()).get_indexes("paper_ledger_entries")
            if index.get("name")
        }
        for column in ("tenant_id", "account_id", "kind", "trade_id", "created_at"):
            name = f"ix_paper_ledger_entries_{column}"
            if name in indexes:
                op.drop_index(name, table_name="paper_ledger_entries")
        op.drop_table("paper_ledger_entries")
    if _table_exists("paper_accounts"):
        indexes = {
            index["name"]
            for index in sa.inspect(op.get_bind()).get_indexes("paper_accounts")
            if index.get("name")
        }
        for column in ("tenant_id", "strategy_config_id", "status", "created_at", "updated_at"):
            name = f"ix_paper_accounts_{column}"
            if name in indexes:
                op.drop_index(name, table_name="paper_accounts")
        op.drop_table("paper_accounts")
