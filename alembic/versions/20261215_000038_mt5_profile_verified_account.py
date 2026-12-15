"""Verified MT5 account facts on a profile (TODO item 18).

Revision ID: 20261215_000038_mt5_profile_verified_account
Revises: 20261215_000037_tenant_strategy_scorecards
Create Date: 2026-12-15

What this migration does:

* adds ``verified_trade_mode``, ``verified_login``, and
  ``verified_server`` to ``mt5_profiles``. They are written only from
  a successful terminal login, never from a form field.

The free (PAPER) plan may use demo accounts only. The profile service
checks the proven values at login, at activation, and before every
queued order sends. A missing value means the account is unverified
and live execution stays blocked.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261215_000038_mt5_profile_verified_account"
down_revision = "20261215_000037_tenant_strategy_scorecards"
branch_labels = None
depends_on = None

COLUMNS = ("verified_trade_mode", "verified_login", "verified_server")


def _table_exists() -> bool:
    return "mt5_profiles" in set(sa.inspect(op.get_bind()).get_table_names())


def _columns() -> set[str]:
    if not _table_exists():
        return set()
    return {row["name"] for row in sa.inspect(op.get_bind()).get_columns("mt5_profiles")}


def upgrade() -> None:
    if not _table_exists():
        return
    existing = _columns()
    if "verified_trade_mode" not in existing:
        op.add_column(
            "mt5_profiles",
            sa.Column("verified_trade_mode", sa.Integer(), nullable=True),
        )
    if "verified_login" not in existing:
        op.add_column(
            "mt5_profiles",
            sa.Column("verified_login", sa.BigInteger(), nullable=True),
        )
    if "verified_server" not in existing:
        op.add_column(
            "mt5_profiles",
            sa.Column("verified_server", sa.String(length=100), nullable=True),
        )


def downgrade() -> None:
    if not _table_exists():
        return
    existing = _columns()
    for name in COLUMNS:
        if name in existing:
            op.drop_column("mt5_profiles", name)
