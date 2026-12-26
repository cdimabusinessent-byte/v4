"""Grant Beacon AI to paid plans.

Revision ID: 20261226_000051_ai_companion_plan
Revises: 20261226_000050_ai_companion
Create Date: 2026-12-26

What this migration does:

* adds ``ai.companion`` to the stored ``plans`` rows for TRADER, DESK and
  ENTERPRISE, and adds the ``ai_messages_per_month`` limit;
* appends the same feature and limit to an existing paid tenant snapshot.
  A snapshot with an empty feature list is left alone: that row already
  resolves its features from the plan catalog.
* PAPER gets no companion access.

Downgrade removes the feature and the limit key from the same rows.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "20261226_000051_ai_companion_plan"
down_revision = "20261226_000050_ai_companion"
branch_labels = None
depends_on = None

FEATURE = "ai.companion"
PLAN_MESSAGES: dict[str, int] = {"TRADER": 3000, "DESK": 12000, "ENTERPRISE": 100000}


def _features(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


def _limits(raw: str | None) -> dict[str, int]:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _with_feature(features: list[str]) -> list[str]:
    """Insert the feature after ``ai.news`` so the stored order matches the
    catalog order that later reads and tests compare against."""
    if FEATURE in features:
        return features
    updated = list(features)
    if "ai.news" in updated:
        updated.insert(updated.index("ai.news") + 1, FEATURE)
    else:
        updated.append(FEATURE)
    return updated


def _update(bind: sa.engine.Connection, table: str, key_column: str, key: str) -> None:
    row = bind.execute(
        sa.text(f"SELECT features_json, limits_json FROM {table} WHERE {key_column} = :key"),
        {"key": key},
    ).first()
    if row is None:
        return
    features = _with_feature(_features(row[0]))
    limits = _limits(row[1])
    limits["ai_messages_per_month"] = PLAN_MESSAGES[key]
    bind.execute(
        sa.text(
            f"UPDATE {table} SET features_json = :features, limits_json = :limits "
            f"WHERE {key_column} = :key"
        ),
        {"features": json.dumps(features), "limits": json.dumps(limits), "key": key},
    )


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "plans" in tables:
        for code in PLAN_MESSAGES:
            _update(bind, "plans", "code", code)
    if "tenant_entitlements" in tables:
        rows = bind.execute(
            sa.text("SELECT tenant_id, plan_code, features_json, limits_json FROM tenant_entitlements")
        ).fetchall()
        for tenant_id, plan_code, features_json, limits_json in rows:
            code = str(plan_code or "").upper()
            if code not in PLAN_MESSAGES:
                continue
            features = _features(features_json)
            if not features:
                # An old row resolves features from the catalog at read time.
                continue
            features = _with_feature(features)
            limits = _limits(limits_json)
            if limits:
                limits["ai_messages_per_month"] = PLAN_MESSAGES[code]
            bind.execute(
                sa.text(
                    "UPDATE tenant_entitlements SET features_json = :features, limits_json = :limits "
                    "WHERE tenant_id = :tenant_id"
                ),
                {
                    "features": json.dumps(features),
                    "limits": json.dumps(limits),
                    "tenant_id": tenant_id,
                },
            )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    targets: list[tuple[str, str, str]] = []
    if "plans" in tables:
        targets.extend(("plans", "code", code) for code in PLAN_MESSAGES)
    if "tenant_entitlements" in tables:
        rows = bind.execute(
            sa.text("SELECT tenant_id, plan_code FROM tenant_entitlements")
        ).fetchall()
        targets.extend(
            ("tenant_entitlements", "tenant_id", tenant_id)
            for tenant_id, plan_code in rows
            if str(plan_code or "").upper() in PLAN_MESSAGES
        )
    for table, key_column, key in targets:
        row = bind.execute(
            sa.text(f"SELECT features_json, limits_json FROM {table} WHERE {key_column} = :key"),
            {"key": key},
        ).first()
        if row is None:
            continue
        features = [item for item in _features(row[0]) if item != FEATURE]
        limits = _limits(row[1])
        limits.pop("ai_messages_per_month", None)
        bind.execute(
            sa.text(
                f"UPDATE {table} SET features_json = :features, limits_json = :limits "
                f"WHERE {key_column} = :key"
            ),
            {"features": json.dumps(features), "limits": json.dumps(limits), "key": key},
        )
