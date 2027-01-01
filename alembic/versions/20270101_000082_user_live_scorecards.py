"""Allow user_live in tenant strategy scorecards.

Revision ID: 20270101_000082_user_live_scorecards
Revises: 20261231_000081_user_live_strategy
Create Date: 2027-01-01

What this migration does (docs/USER_STRATEGY_ON_MT5_PLAN.md, Phase 5):

* allows ``user_live`` in the ``tenant_strategy_scorecards.track`` check
  constraint, so every ``user_live`` config version keeps its own live
  scorecard;
* leaves the existing unique constraint on
  ``(tenant_id, strategy_config_id, config_version, track)`` unchanged.

Downgrade deletes ``user_live`` scorecard rows before restoring the older
constraint, because those rows cannot satisfy the old check.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270101_000082_user_live_scorecards"
down_revision = "20261231_000081_user_live_strategy"
branch_labels = None
depends_on = None

TABLE = "tenant_strategy_scorecards"
TRACK_CONSTRAINT = "ck_tenant_scorecards_track"
OLD_TRACK_CHECK = "track IN ('beacon_default', 'user_paper')"
NEW_TRACK_CHECK = "track IN ('beacon_default', 'user_paper', 'user_live')"


def _table_exists(table: str) -> bool:
    return table in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if not _table_exists(TABLE):
        return
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(TABLE, recreate="always") as batch:
            batch.drop_constraint(TRACK_CONSTRAINT, type_="check")
            batch.create_check_constraint(TRACK_CONSTRAINT, NEW_TRACK_CHECK)
    else:
        op.drop_constraint(TRACK_CONSTRAINT, TABLE, type_="check")
        op.create_check_constraint(TRACK_CONSTRAINT, TABLE, NEW_TRACK_CHECK)


def downgrade() -> None:
    if not _table_exists(TABLE):
        return
    bind = op.get_bind()
    # user_live rows cannot satisfy the restored two-track check constraint.
    bind.execute(sa.text(f"DELETE FROM {TABLE} WHERE track = 'user_live'"))
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(TABLE, recreate="always") as batch:
            batch.drop_constraint(TRACK_CONSTRAINT, type_="check")
            batch.create_check_constraint(TRACK_CONSTRAINT, OLD_TRACK_CHECK)
    else:
        op.drop_constraint(TRACK_CONSTRAINT, TABLE, type_="check")
        op.create_check_constraint(TRACK_CONSTRAINT, TABLE, OLD_TRACK_CHECK)
