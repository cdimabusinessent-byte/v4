"""Market Intelligence Engine core tables (Phase 1).

Revision ID: 20261227_000054_market_intelligence_core
Revises: 20261227_000053_ai_companion_voice
Create Date: 2026-12-27

What this migration does:

* creates the global source registry ``intelligence_sources``;
* creates the append-only health table ``intelligence_source_health``;
* creates the tenant-owned ``intelligence_user_preferences`` table and gives
  it a forced row-level security policy on PostgreSQL.

The public tables stay outside ``RLS_TENANT_TABLES``. Only the preference
table is tenant-owned.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000054_market_intelligence_core"
down_revision = "20261227_000053_ai_companion_voice"
branch_labels = None
depends_on = None

TENANT_TABLES = ("intelligence_user_preferences",)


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


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def upgrade() -> None:
    if not _table_exists("intelligence_sources"):
        op.create_table(
            "intelligence_sources",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("code", sa.String(length=80), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("kind", sa.String(length=20), nullable=False, server_default="rss"),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("poll_seconds", sa.Integer(), nullable=False, server_default="900"),
            sa.Column("terms_reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("terms_note", sa.Text(), nullable=False, server_default=""),
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("code", name="uq_intelligence_sources_code"),
        )
        for column in ("code", "enabled", "kind", "created_at", "updated_at"):
            op.create_index(f"ix_intelligence_sources_{column}", "intelligence_sources", [column])

    if not _table_exists("intelligence_source_health"):
        op.create_table(
            "intelligence_source_health",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("http_status", sa.Integer(), nullable=True),
            sa.Column("items", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("error_code", sa.String(length=80), nullable=True),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["source_id"], ["intelligence_sources.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        for column in ("source_id", "checked_at", "ok"):
            op.create_index(f"ix_intelligence_source_health_{column}", "intelligence_source_health", [column])

    if not _table_exists("intelligence_user_preferences"):
        op.create_table(
            "intelligence_user_preferences",
            sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
            sa.Column("tenant_id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=True),
            sa.Column("watchlist_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("notify_events", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("notify_anomalies", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("min_importance", sa.String(length=20), nullable=False, server_default="high"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
            sa.ForeignKeyConstraint(["user_id"], ["app_users.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "tenant_id",
                "user_id",
                name="uq_intelligence_user_preferences_tenant_user",
            ),
        )
        for column in ("tenant_id", "user_id", "updated_at"):
            op.create_index(
                f"ix_intelligence_user_preferences_{column}",
                "intelligence_user_preferences",
                [column],
            )

    _rls()


def downgrade() -> None:
    for table in (
        "intelligence_user_preferences",
        "intelligence_source_health",
        "intelligence_sources",
    ):
        if _table_exists(table):
            op.drop_table(table)
