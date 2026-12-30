"""Add the plan catalog, subscriptions, and the entitlement snapshot (M1).

Revision ID: 20261213_000027_saas_plans
Revises: 20261212_000026_password_reset_and_invites
Create Date: 2026-12-13

What this migration does:

* creates ``plans`` (global catalog, no tenant column, no RLS) and seeds the
  four launch plans;
* creates ``subscriptions`` (one row per tenant) and gives it a forced
  row-level security policy on PostgreSQL;
* adds the snapshot columns ``features_json``, ``limits_json``, ``status`` and
  ``source`` to ``tenant_entitlements``;
* backfills every existing tenant from its old ``plan_code`` and gives it a
  subscription row, so no tenant is left without access.

The seed values here must equal ``app.services.plans.PLAN_CATALOG``.
``tests/test_saas_plans.py`` checks that they do.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "20261213_000027_saas_plans"
down_revision = "20261212_000026_password_reset_and_invites"
branch_labels = None
depends_on = None

PAPER_FEATURES = ["exec.paper", "research.backtest", "strategies.run"]
TRADER_FEATURES = PAPER_FEATURES + [
    "ai.news",
    "exec.live",
    "exec.auto",
    "profiles.multi",
    "research.portfolio",
    "research.export",
    "risk.var",
    "data.export",
]
DESK_FEATURES = TRADER_FEATURES + ["workers.multi", "ops.evidence", "api.access", "support.priority"]
ENTERPRISE_FEATURES = DESK_FEATURES + ["branding"]

PLAN_ROWS = (
    {
        "code": "PAPER",
        "name": "Paper",
        "price_cents": 0,
        "currency": "USD",
        "interval": "MONTH",
        "features_json": json.dumps(PAPER_FEATURES),
        "limits_json": json.dumps(
            {
                "max_profiles": 1,
                "max_active_workers": 1,
                "max_members": 1,
                "max_execution_pairs": 2,
                "research_runs_per_month": 50,
                "api_requests_per_minute": 0,
            }
        ),
        "is_public": True,
        "sort_order": 10,
    },
    {
        "code": "TRADER",
        "name": "Trader",
        "price_cents": 1500,
        "currency": "USD",
        "interval": "MONTH",
        "features_json": json.dumps(TRADER_FEATURES),
        "limits_json": json.dumps(
            {
                "max_profiles": 1,
                "max_active_workers": 1,
                "max_members": 1,
                "max_execution_pairs": 2,
                "research_runs_per_month": 500,
                "api_requests_per_minute": 0,
            }
        ),
        "is_public": True,
        "sort_order": 20,
    },
    {
        "code": "DESK",
        "name": "Desk",
        "price_cents": 14900,
        "currency": "USD",
        "interval": "MONTH",
        "features_json": json.dumps(DESK_FEATURES),
        "limits_json": json.dumps(
            {
                "max_profiles": 15,
                "max_active_workers": 3,
                "max_members": 5,
                "max_execution_pairs": 10,
                "research_runs_per_month": 5000,
                "api_requests_per_minute": 120,
            }
        ),
        "is_public": True,
        "sort_order": 30,
    },
    {
        "code": "ENTERPRISE",
        "name": "Enterprise",
        "price_cents": 0,
        "currency": "USD",
        "interval": "MONTH",
        "features_json": json.dumps(ENTERPRISE_FEATURES),
        "limits_json": json.dumps(
            {
                "max_profiles": 50,
                "max_active_workers": 10,
                "max_members": 50,
                "max_execution_pairs": 50,
                "research_runs_per_month": 100000,
                "api_requests_per_minute": 600,
            }
        ),
        "is_public": True,
        "sort_order": 40,
    },
)


def _plan_table() -> sa.TableClause:
    return sa.table(
        "plans",
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("price_cents", sa.Integer),
        sa.column("currency", sa.String),
        sa.column("interval", sa.String),
        sa.column("features_json", sa.Text),
        sa.column("limits_json", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("sort_order", sa.Integer),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )


def _entitlement_table() -> sa.TableClause:
    return sa.table(
        "tenant_entitlements",
        sa.column("tenant_id", sa.String),
        sa.column("plan_code", sa.String),
        sa.column("max_profiles", sa.Integer),
        sa.column("max_active_workers", sa.Integer),
        sa.column("live_execution_allowed", sa.Boolean),
        sa.column("features_json", sa.Text),
        sa.column("limits_json", sa.Text),
        sa.column("status", sa.String),
        sa.column("source", sa.String),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )


def _subscription_table() -> sa.TableClause:
    return sa.table(
        "subscriptions",
        sa.column("tenant_id", sa.String),
        sa.column("plan_code", sa.String),
        sa.column("status", sa.String),
        sa.column("provider", sa.String),
        sa.column("seats", sa.Integer),
        sa.column("cancel_at_period_end", sa.Boolean),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("interval", sa.String(length=10), nullable=False, server_default="MONTH"),
        sa.Column("features_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("limits_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("code"),
    )

    now = datetime.now(UTC)
    op.bulk_insert(_plan_table(), [dict(row, updated_at=now) for row in PLAN_ROWS])

    op.create_table(
        "subscriptions",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("plan_code", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("provider", sa.String(length=20), nullable=False, server_default="internal"),
        sa.Column("provider_customer_id", sa.String(length=120), nullable=True),
        sa.Column("provider_subscription_id", sa.String(length=120), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["plan_code"], ["plans.code"]),
        sa.PrimaryKeyConstraint("tenant_id"),
        sa.UniqueConstraint("provider_subscription_id", name="uq_subscription_provider_id"),
    )
    op.create_index("ix_subscriptions_plan_code", "subscriptions", ["plan_code"])
    op.create_index("ix_subscriptions_status", "subscriptions", ["status"])
    op.create_index("ix_subscriptions_provider_customer_id", "subscriptions", ["provider_customer_id"])
    op.create_index("ix_subscriptions_provider_subscription_id", "subscriptions", ["provider_subscription_id"])
    op.create_index("ix_subscriptions_current_period_end", "subscriptions", ["current_period_end"])

    bind = op.get_bind()
    # A partial database or a synthetic test fixture can reach this revision
    # without the tenancy tables from migration 17. Only a database that has
    # them gets the snapshot columns and the backfill.
    if "tenant_entitlements" in sa.inspect(bind).get_table_names():
        op.add_column("tenant_entitlements", sa.Column("features_json", sa.Text(), nullable=False, server_default="[]"))
        op.add_column("tenant_entitlements", sa.Column("limits_json", sa.Text(), nullable=False, server_default="{}"))
        op.add_column("tenant_entitlements", sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"))
        op.add_column("tenant_entitlements", sa.Column("source", sa.String(length=20), nullable=False, server_default="PLAN"))
        op.create_index("ix_tenant_entitlements_status", "tenant_entitlements", ["status"])

    # Backfill: every existing tenant keeps its plan, gains the snapshot, and
    # gets a subscription row so a missing row never means "no access".
    plans_by_code = {row["code"]: row for row in PLAN_ROWS}
    entitlements = _entitlement_table()
    subscriptions = _subscription_table()
    existing = bind.execute(sa.select(entitlements.c.tenant_id, entitlements.c.plan_code)).all() if "tenant_entitlements" in sa.inspect(bind).get_table_names() else []
    for tenant_id, plan_code in existing:
        spec = plans_by_code.get(str(plan_code or "").upper(), plans_by_code["PAPER"])
        limits = json.loads(spec["limits_json"])
        features = json.loads(spec["features_json"])
        bind.execute(
            entitlements.update()
            .where(entitlements.c.tenant_id == tenant_id)
            .values(
                plan_code=spec["code"],
                max_profiles=int(limits.get("max_profiles", 3)),
                max_active_workers=int(limits.get("max_active_workers", 1)),
                live_execution_allowed="exec.live" in features,
                features_json=json.dumps(features),
                limits_json=json.dumps(limits),
                status="ACTIVE",
                source="PLAN",
                updated_at=now,
            )
        )
        found = bind.execute(
            sa.select(subscriptions.c.tenant_id).where(subscriptions.c.tenant_id == tenant_id)
        ).first()
        if found is None:
            bind.execute(
                subscriptions.insert().values(
                    tenant_id=tenant_id,
                    plan_code=spec["code"],
                    status="ACTIVE",
                    provider="internal",
                    seats=1,
                    cancel_at_period_end=False,
                    created_at=now,
                    updated_at=now,
                )
            )

    if bind.dialect.name == "postgresql":
        op.execute(sa.text('ALTER TABLE "subscriptions" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text('ALTER TABLE "subscriptions" FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "subscriptions"'))
        op.execute(
            sa.text(
                "CREATE POLICY beacon_tenant_isolation ON \"subscriptions\" "
                "USING (tenant_id = current_setting('app.tenant_id', true)) "
                "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )


def downgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "tenant_entitlements" in tables:
        op.drop_index("ix_tenant_entitlements_status", table_name="tenant_entitlements")
        with op.batch_alter_table("tenant_entitlements") as batch:
            batch.drop_column("source")
            batch.drop_column("status")
            batch.drop_column("limits_json")
            batch.drop_column("features_json")
    op.drop_index("ix_subscriptions_current_period_end", table_name="subscriptions")
    op.drop_index("ix_subscriptions_provider_subscription_id", table_name="subscriptions")
    op.drop_index("ix_subscriptions_provider_customer_id", table_name="subscriptions")
    op.drop_index("ix_subscriptions_status", table_name="subscriptions")
    op.drop_index("ix_subscriptions_plan_code", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_table("plans")
