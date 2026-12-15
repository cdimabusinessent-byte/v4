"""Add per-tenant strategy configs (two-track design).

Revision ID: 20261215_000034_strategy_configs
Revises: 20261214_000033_global_tables_rls
Create Date: 2026-12-15

What this migration does:

* creates ``strategy_configs`` with a ``track`` (``beacon_default`` or
  ``user_paper``) and a ``status`` (``active`` or ``inactive``);
* adds a partial unique index so a tenant has at most one active Beacon
  default config, while user paper configs are not limited by that index;
* adds a nullable ``strategy_config_id`` column to ``mt5_profiles``,
  ``trades`` and ``execution_requests``;
* gives ``strategy_configs`` a forced row-level security policy on PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_000034_strategy_configs"
down_revision = "20261214_000033_global_tables_rls"
branch_labels = None
depends_on = None

TENANT_TABLES = ("strategy_configs",)
CONFIG_REFERENCE_TABLES = ("mt5_profiles", "trades", "execution_requests")
ACTIVE_BEACON_DEFAULT = "track = 'beacon_default' AND status = 'active'"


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


def _column_names(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _index_names(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table) if index.get("name")}


def _foreign_key_names(table: str) -> set[str]:
    return {
        constraint["name"]
        for constraint in sa.inspect(op.get_bind()).get_foreign_keys(table)
        if constraint.get("name")
    }


def upgrade() -> None:
    if not _table_exists("strategy_configs"):
        op.create_table(
            "strategy_configs",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("name", sa.String(length=120), nullable=False),
            sa.Column("track", sa.String(length=20), nullable=False, server_default="user_paper"),
            sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
            sa.Column("strategy_names", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("parameters_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.CheckConstraint("track IN ('beacon_default', 'user_paper')", name="ck_strategy_configs_track"),
            sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_strategy_configs_status"),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("tenant_id", "name", name="uq_strategy_configs_tenant_name"),
        )
        for column in ("tenant_id", "track", "status", "created_at", "updated_at"):
            op.create_index(f"ix_strategy_configs_{column}", "strategy_configs", [column])
        op.create_index(
            "uq_strategy_configs_one_active_beacon_default_per_tenant",
            "strategy_configs",
            ["tenant_id"],
            unique=True,
            postgresql_where=sa.text(ACTIVE_BEACON_DEFAULT),
            sqlite_where=sa.text(ACTIVE_BEACON_DEFAULT),
        )
    _rls()

    for table in CONFIG_REFERENCE_TABLES:
        if not _table_exists(table):
            continue
        if "strategy_config_id" not in _column_names(table):
            with op.batch_alter_table(table) as batch:
                batch.add_column(sa.Column("strategy_config_id", sa.Integer(), nullable=True))
                batch.create_foreign_key(
                    f"fk_{table}_strategy_config_id",
                    "strategy_configs",
                    ["strategy_config_id"],
                    ["id"],
                )
        if f"ix_{table}_strategy_config_id" not in _index_names(table):
            op.create_index(f"ix_{table}_strategy_config_id", table, ["strategy_config_id"])


def downgrade() -> None:
    for table in reversed(CONFIG_REFERENCE_TABLES):
        if not _table_exists(table):
            continue
        if "strategy_config_id" in _column_names(table):
            index_name = f"ix_{table}_strategy_config_id"
            foreign_key_name = f"fk_{table}_strategy_config_id"
            has_index = index_name in _index_names(table)
            has_foreign_key = foreign_key_name in _foreign_key_names(table)
            with op.batch_alter_table(table) as batch:
                if has_index:
                    batch.drop_index(index_name)
                if has_foreign_key:
                    batch.drop_constraint(foreign_key_name, type_="foreignkey")
                batch.drop_column("strategy_config_id")
        elif f"ix_{table}_strategy_config_id" in _index_names(table):
            op.drop_index(f"ix_{table}_strategy_config_id", table_name=table)

    if _table_exists("strategy_configs"):
        indexes = _index_names("strategy_configs")
        for name in (
            "uq_strategy_configs_one_active_beacon_default_per_tenant",
            "ix_strategy_configs_tenant_id",
            "ix_strategy_configs_track",
            "ix_strategy_configs_status",
            "ix_strategy_configs_created_at",
            "ix_strategy_configs_updated_at",
        ):
            if name in indexes:
                op.drop_index(name, table_name="strategy_configs")
        op.drop_table("strategy_configs")
