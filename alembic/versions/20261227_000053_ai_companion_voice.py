"""AI companion voice fields (Phase G).

Revision ID: 20261227_000053_ai_companion_voice
Revises: 20261226_000052_ai_companion_idempotency
Create Date: 2026-12-27

What this migration does:

* adds voice preference fields to ``ai_user_preferences``;
* adds daily voice seconds and monthly voice character counters to
  ``ai_usage_records``.

Existing rows get safe defaults: voice controls on, empty voice name (the
server falls back to configured default), speed 1.0, not muted, zero usage.
Downgrade removes the added columns. No new table is created.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261227_000053_ai_companion_voice"
down_revision = "20261226_000052_ai_companion_idempotency"
branch_labels = None
depends_on = None

PREFERENCE_COLUMNS = (
    ("voice_enabled", sa.Column("voice_enabled", sa.Boolean(), nullable=False, server_default=sa.true())),
    ("voice_name", sa.Column("voice_name", sa.String(length=40), nullable=False, server_default="")),
    ("voice_speed", sa.Column("voice_speed", sa.Float(), nullable=False, server_default="1.0")),
    ("voice_muted", sa.Column("voice_muted", sa.Boolean(), nullable=False, server_default=sa.false())),
)
USAGE_COLUMNS = (
    ("voice_seconds", sa.Column("voice_seconds", sa.Integer(), nullable=False, server_default="0")),
    ("voice_characters", sa.Column("voice_characters", sa.Integer(), nullable=False, server_default="0")),
)


def _columns(table: str) -> set[str]:
    bind = op.get_bind()
    if table not in set(sa.inspect(bind).get_table_names()):
        return set()
    return {column["name"] for column in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    existing = _columns("ai_user_preferences")
    if existing:
        for name, column in PREFERENCE_COLUMNS:
            if name not in existing:
                op.add_column("ai_user_preferences", column)
    existing = _columns("ai_usage_records")
    if existing:
        for name, column in USAGE_COLUMNS:
            if name not in existing:
                op.add_column("ai_usage_records", column)


def downgrade() -> None:
    existing = _columns("ai_usage_records")
    if existing:
        with op.batch_alter_table("ai_usage_records") as batch_op:
            for name, _column in reversed(USAGE_COLUMNS):
                if name in existing:
                    batch_op.drop_column(name)
    existing = _columns("ai_user_preferences")
    if existing:
        with op.batch_alter_table("ai_user_preferences") as batch_op:
            for name, _column in reversed(PREFERENCE_COLUMNS):
                if name in existing:
                    batch_op.drop_column(name)
