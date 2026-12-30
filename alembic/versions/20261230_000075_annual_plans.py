"""Add annual billing plan variants.

Revision ID: 20261230_000075_annual_plans
Revises: 20261230_000074_intelligence_reminder_lead
Create Date: 2026-12-30
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

from app.services.plans import PLAN_CATALOG

revision = "20261230_000075_annual_plans"
down_revision = "20261230_000074_intelligence_reminder_lead"
branch_labels = None
depends_on = None

ANNUAL_CODES = ("TRADER_ANNUAL", "DESK_ANNUAL")


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "plans" not in tables:
        return
    for code in ANNUAL_CODES:
        spec = PLAN_CATALOG[code]
        exists = bind.execute(
            sa.text("SELECT 1 FROM plans WHERE code = :code"), {"code": code}
        ).first()
        if exists is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO plans (code, name, price_cents, currency, interval, "
                "features_json, limits_json, is_public, sort_order) "
                "VALUES (:code, :name, :price_cents, :currency, :interval, "
                ":features_json, :limits_json, :is_public, :sort_order)"
            ),
            {
                "code": spec.code,
                "name": spec.name,
                "price_cents": spec.price_cents,
                "currency": spec.currency,
                "interval": spec.interval,
                "features_json": json.dumps(list(spec.features)),
                "limits_json": json.dumps(dict(spec.limits)),
                "is_public": spec.is_public,
                "sort_order": spec.sort_order,
            },
        )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "plans" not in tables:
        return
    bind.execute(
        sa.text("DELETE FROM plans WHERE code IN :codes").bindparams(
            sa.bindparam("codes", expanding=True)
        ),
        {"codes": list(ANNUAL_CODES)},
    )
