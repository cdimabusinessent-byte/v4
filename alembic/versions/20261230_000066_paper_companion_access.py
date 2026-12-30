"""Give the Paper plan access to the Beacon AI companion.

Revision ID: 20261230_000066_paper_companion_access
Revises: 20261229_000065_referral_attributions
Create Date: 2026-12-30

What this migration does:

* adds ``ai.companion`` and the ``ai_messages_per_month`` limit to the stored
  ``plans`` row for PAPER;
* appends the feature to a PAPER tenant snapshot with a non-empty feature list
  and fills the catalog limits. An empty feature list is left alone: that row
  already resolves its features from the plan catalog.

Downgrade removes the feature and the message limit from the same rows.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "20261230_000066_paper_companion_access"
down_revision = "20261229_000065_referral_attributions"
branch_labels = None
depends_on = None

FEATURE = "ai.companion"
PAPER_LIMITS: dict[str, int] = {
    "max_profiles": 1,
    "max_active_workers": 1,
    "max_members": 1,
    "max_execution_pairs": 2,
    "research_runs_per_month": 50,
    "ai_messages_per_month": 300,
    "api_requests_per_minute": 0,
}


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
    if FEATURE in features:
        return features
    return [*features, FEATURE]


def _update_row(bind: sa.engine.Connection, table: str, key_column: str, key: str) -> None:
    row = bind.execute(
        sa.text(f"SELECT features_json, limits_json FROM {table} WHERE {key_column} = :key"),
        {"key": key},
    ).first()
    if row is None:
        return
    features = _features(row[0])
    if features:
        features = _with_feature(features)
    limits = {**PAPER_LIMITS, **_limits(row[1])}
    limits.setdefault("ai_messages_per_month", PAPER_LIMITS["ai_messages_per_month"])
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
        _update_row(bind, "plans", "code", "PAPER")
    if "tenant_entitlements" in tables:
        rows = bind.execute(
            sa.text("SELECT tenant_id, plan_code FROM tenant_entitlements")
        ).fetchall()
        for tenant_id, plan_code in rows:
            if str(plan_code or "").upper() != "PAPER":
                continue
            _update_row(bind, "tenant_entitlements", "tenant_id", tenant_id)


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    targets: list[tuple[str, str, str]] = []
    if "plans" in tables:
        targets.append(("plans", "code", "PAPER"))
    if "tenant_entitlements" in tables:
        rows = bind.execute(
            sa.text("SELECT tenant_id, plan_code FROM tenant_entitlements")
        ).fetchall()
        targets.extend(
            ("tenant_entitlements", "tenant_id", tenant_id)
            for tenant_id, plan_code in rows
            if str(plan_code or "").upper() == "PAPER"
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
