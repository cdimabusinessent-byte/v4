"""Add the user_live strategy track and profile binding.

Revision ID: 20261231_000081_user_live_strategy
Revises: 20261230_000080_manual_signal_optin
Create Date: 2027-01-01

What this migration does (docs/USER_STRATEGY_ON_MT5_PLAN.md, Phase 1):

* allows ``user_live`` in the ``strategy_configs.track`` check constraint;
* adds nullable ``mt5_profile_id`` (foreign key to ``mt5_profiles.id``),
  ``live_enabled_at`` and ``live_disabled_reason`` columns;
* adds the partial unique index
  ``uq_strategy_configs_one_active_user_live_per_profile`` so one MT5 profile
  runs at most one active ``user_live`` config at a time.

Downgrade deletes ``user_live`` rows before restoring the two-track check
constraint, because those rows cannot satisfy the old constraint.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261231_000081_user_live_strategy"
down_revision = "20261230_000080_manual_signal_optin"
branch_labels = None
depends_on = None

TRACK_CONSTRAINT = "ck_strategy_configs_track"
OLD_TRACK_CHECK = "track IN ('beacon_default', 'user_paper')"
NEW_TRACK_CHECK = "track IN ('beacon_default', 'user_paper', 'user_live')"
FK_NAME = "fk_strategy_configs_mt5_profile_id"
PROFILE_INDEX = "ix_strategy_configs_mt5_profile_id"
LIVE_INDEX = "uq_strategy_configs_one_active_user_live_per_profile"
NEW_COLUMNS = (
    ("mt5_profile_id", sa.Integer()),
    ("live_enabled_at", sa.DateTime(timezone=True)),
    ("live_disabled_reason", sa.String(length=255)),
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
        return
    bind = op.get_bind()
    columns = _column_names("strategy_configs")
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("strategy_configs", recreate="always") as batch:
            for name, column_type in NEW_COLUMNS:
                if name not in columns:
                    batch.add_column(sa.Column(name, column_type, nullable=True))
            if "mt5_profile_id" not in columns:
                batch.create_foreign_key(
                    FK_NAME, "mt5_profiles", ["mt5_profile_id"], ["id"]
                )
            batch.drop_constraint(TRACK_CONSTRAINT, type_="check")
            batch.create_check_constraint(TRACK_CONSTRAINT, NEW_TRACK_CHECK)
    else:
        for name, column_type in NEW_COLUMNS:
            if name not in columns:
                op.add_column("strategy_configs", sa.Column(name, column_type, nullable=True))
        if FK_NAME not in _foreign_key_names("strategy_configs"):
            op.create_foreign_key(
                FK_NAME, "strategy_configs", "mt5_profiles", ["mt5_profile_id"], ["id"]
            )
        op.drop_constraint(TRACK_CONSTRAINT, "strategy_configs", type_="check")
        op.create_check_constraint(TRACK_CONSTRAINT, "strategy_configs", NEW_TRACK_CHECK)

    indexes = _index_names("strategy_configs")
    if PROFILE_INDEX not in indexes:
        op.create_index(PROFILE_INDEX, "strategy_configs", ["mt5_profile_id"])
    if LIVE_INDEX not in indexes:
        op.create_index(
            LIVE_INDEX,
            "strategy_configs",
            ["mt5_profile_id"],
            unique=True,
            postgresql_where=sa.text("track = 'user_live' AND status = 'active'"),
            sqlite_where=sa.text("track = 'user_live' AND status = 'active'"),
        )


def downgrade() -> None:
    if not _table_exists("strategy_configs"):
        return
    bind = op.get_bind()
    # user_live rows cannot satisfy the restored two-track check constraint.
    bind.execute(sa.text("DELETE FROM strategy_configs WHERE track = 'user_live'"))
    columns = _column_names("strategy_configs")
    indexes = _index_names("strategy_configs")
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("strategy_configs", recreate="always") as batch:
            if LIVE_INDEX in indexes:
                batch.drop_index(LIVE_INDEX)
            if PROFILE_INDEX in indexes:
                batch.drop_index(PROFILE_INDEX)
            if FK_NAME in _foreign_key_names("strategy_configs"):
                batch.drop_constraint(FK_NAME, type_="foreignkey")
            for name, _column_type in reversed(NEW_COLUMNS):
                if name in columns:
                    batch.drop_column(name)
            batch.drop_constraint(TRACK_CONSTRAINT, type_="check")
            batch.create_check_constraint(TRACK_CONSTRAINT, OLD_TRACK_CHECK)
    else:
        for name in (LIVE_INDEX, PROFILE_INDEX):
            if name in indexes:
                op.drop_index(name, table_name="strategy_configs")
        if FK_NAME in _foreign_key_names("strategy_configs"):
            op.drop_constraint(FK_NAME, "strategy_configs", type_="foreignkey")
        for name, _column_type in reversed(NEW_COLUMNS):
            if name in columns:
                op.drop_column("strategy_configs", name)
        op.drop_constraint(TRACK_CONSTRAINT, "strategy_configs", type_="check")
        op.create_check_constraint(TRACK_CONSTRAINT, "strategy_configs", OLD_TRACK_CHECK)
