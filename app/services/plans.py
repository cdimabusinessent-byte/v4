"""Plan catalog and entitlement snapshot for the membership product.

One module owns the plan data:

* :data:`PLAN_CATALOG` is the source of truth in code, so a database without
  the seed still resolves plans (tests, a fresh SQLite file, a restored dump).
* :func:`seed_plans` copies the catalog into the ``plans`` table.
* :func:`apply_plan` rebuilds a tenant's entitlement snapshot and subscription.
* :func:`tenant_plan_payload` is the one shape the UI reads.

Feature codes never change. Plans change which codes they include.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace as _replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Plan, Subscription, TenantEntitlement

DEFAULT_PLAN_CODE = "PAPER"


@dataclass(frozen=True, slots=True)
class PlanSpec:
    code: str
    name: str
    price_cents: int
    currency: str
    interval: str
    features: tuple[str, ...]
    limits: dict[str, int] = field(default_factory=dict)
    is_public: bool = True
    sort_order: int = 0


_PAPER_FEATURES = ("exec.paper", "research.backtest", "strategies.run", "ai.companion")
_TRADER_FEATURES = (
    "exec.paper",
    "research.backtest",
    "strategies.run",
    "ai.news",
    "ai.companion",
    "exec.live",
    "exec.auto",
    "profiles.multi",
    "research.portfolio",
    "research.export",
    "risk.var",
    "data.export",
)
_DESK_FEATURES = _TRADER_FEATURES + ("workers.multi", "ops.evidence", "api.access", "support.priority")
_ENTERPRISE_FEATURES = _DESK_FEATURES + ("branding",)

# Keep these values in step with the seed in migration 20261213_000027_saas_plans;
# tests/test_saas_plans.py compares the two.
PLAN_CATALOG: dict[str, PlanSpec] = {
    "PAPER": PlanSpec(
        code="PAPER",
        name="Paper",
        price_cents=0,
        currency="USD",
        interval="MONTH",
        features=_PAPER_FEATURES,
        limits={
            "max_profiles": 1,
            "max_active_workers": 1,
            "max_members": 1,
            "max_execution_pairs": 2,
            "research_runs_per_month": 50,
            "ai_messages_per_month": 300,
            "api_requests_per_minute": 0,
        },
        sort_order=10,
    ),
    "TRADER": PlanSpec(
        code="TRADER",
        name="Trader",
        price_cents=1500,
        currency="USD",
        interval="MONTH",
        features=_TRADER_FEATURES,
        limits={
            "max_profiles": 1,
            "max_active_workers": 1,
            "max_members": 1,
            "max_execution_pairs": 2,
            "research_runs_per_month": 500,
            "ai_messages_per_month": 3000,
            "api_requests_per_minute": 0,
        },
        sort_order=20,
    ),
    "DESK": PlanSpec(
        code="DESK",
        name="Desk",
        price_cents=14900,
        currency="USD",
        interval="MONTH",
        features=_DESK_FEATURES,
        limits={
            "max_profiles": 15,
            "max_active_workers": 3,
            "max_members": 5,
            "max_execution_pairs": 10,
            "research_runs_per_month": 5000,
            "ai_messages_per_month": 12000,
            "api_requests_per_minute": 120,
        },
        sort_order=30,
    ),
    "ENTERPRISE": PlanSpec(
        code="ENTERPRISE",
        name="Enterprise",
        price_cents=0,
        currency="USD",
        interval="MONTH",
        features=_ENTERPRISE_FEATURES,
        limits={
            "max_profiles": 50,
            "max_active_workers": 10,
            "max_members": 50,
            "max_execution_pairs": 50,
            "research_runs_per_month": 100000,
            "ai_messages_per_month": 100000,
            "api_requests_per_minute": 600,
        },
        sort_order=40,
    ),
}

# Annual variants reuse a monthly plan's features and limits at a ten-month
# price, so the catalog does not repeat them.
for _base, _annual, _order in (("TRADER", "TRADER_ANNUAL", 21), ("DESK", "DESK_ANNUAL", 31)):
    _spec = PLAN_CATALOG[_base]
    PLAN_CATALOG[_annual] = _replace(
        _spec,
        code=_annual,
        name=f"{_spec.name} Annual",
        price_cents=_spec.price_cents * 10,
        interval="YEAR",
        sort_order=_order,
        is_public=False,
    )

PLAN_CODES: tuple[str, ...] = tuple(PLAN_CATALOG)

FEATURE_LABELS: dict[str, str] = {
    "ai.companion": "Beacon AI companion",
    "exec.paper": "Paper execution",
    "exec.live": "Live broker execution",
    "exec.auto": "Scheduled automation",
    "profiles.multi": "More than one MT5 profile",
    "workers.multi": "More than one active worker",
    "research.backtest": "Single-symbol backtests",
    "research.portfolio": "Portfolio and batch backtests",
    "research.export": "Research artifact export",
    "strategies.run": "Run published strategies",
    "strategies.publish": "Publish or retire strategies",
    "risk.var": "Measured VaR and expected shortfall",
    "ops.evidence": "Deployment, restore and rotation evidence",
    "data.export": "Journal and audit CSV export",
    "api.access": "Personal API keys",
    "support.priority": "Priority support",
    "branding": "Remove Beacon branding",
}

PLAN_NAMES: dict[str, str] = {code: spec.name for code, spec in PLAN_CATALOG.items()}


def _spec(code: str) -> PlanSpec:
    """Return the catalog entry, or the free plan for an unknown code."""
    return PLAN_CATALOG.get((code or "").strip().upper(), PLAN_CATALOG[DEFAULT_PLAN_CODE])


def features_for(code: str) -> tuple[str, ...]:
    return _spec(code).features


def limits_for(code: str) -> dict[str, int]:
    return dict(_spec(code).limits)


def live_execution_allowed(code: str) -> bool:
    return "exec.live" in _spec(code).features


def has_feature(entitlement: TenantEntitlement | None, feature: str) -> bool:
    """Read a feature from the stored snapshot, never from the plan name.

    A row created before the snapshot existed (or by a fixture that sets only
    the legacy columns) has an empty list. It resolves from the catalog entry
    for its ``plan_code``, so an old row is never locked out by accident.
    """
    if entitlement is None:
        return False
    try:
        stored = json.loads(entitlement.features_json or "[]")
    except ValueError:
        stored = []
    if not stored:
        stored = list(_spec(entitlement.plan_code).features)
    return feature in stored


def seed_plans(db: Session) -> int:
    """Insert or update every catalog plan. Idempotent; the caller commits."""
    written = 0
    for spec in PLAN_CATALOG.values():
        row = db.get(Plan, spec.code)
        if row is None:
            row = Plan(code=spec.code)
            db.add(row)
        row.name = spec.name
        row.price_cents = spec.price_cents
        row.currency = spec.currency
        row.interval = spec.interval
        row.features_json = json.dumps(list(spec.features))
        row.limits_json = json.dumps(dict(spec.limits))
        row.is_public = spec.is_public
        row.sort_order = spec.sort_order
        written += 1
    return written


def _snapshot_fields(code: str) -> dict[str, Any]:
    spec = _spec(code)
    limits = dict(spec.limits)
    return {
        "plan_code": spec.code,
        "max_profiles": int(limits.get("max_profiles", 3)),
        "max_active_workers": int(limits.get("max_active_workers", 1)),
        "live_execution_allowed": "exec.live" in spec.features,
        "features_json": json.dumps(list(spec.features)),
        "limits_json": json.dumps(limits),
    }


def provision_tenant_plan(db: Session, tenant_id: str, plan_code: str = DEFAULT_PLAN_CODE) -> tuple[TenantEntitlement, Subscription]:
    """Create the entitlement snapshot and subscription for a new tenant.

    The caller commits. A new tenant is always ``ACTIVE``: the free plan never
    expires, and a paid plan starts life as a trial or an active subscription
    that a webhook later confirms.
    """
    fields = _snapshot_fields(plan_code)
    entitlement = db.get(TenantEntitlement, tenant_id)
    if entitlement is None:
        entitlement = TenantEntitlement(tenant_id=tenant_id, status="ACTIVE", source="PLAN")
        db.add(entitlement)
    for key, value in fields.items():
        setattr(entitlement, key, value)
    subscription = db.get(Subscription, tenant_id)
    if subscription is None:
        subscription = Subscription(tenant_id=tenant_id)
        db.add(subscription)
    subscription.plan_code = entitlement.plan_code
    subscription.status = "ACTIVE"
    subscription.provider = "internal"
    subscription.seats = 1

    # Seed the monthly credit allowance for the plan. Imported here to avoid
    # a circular import between the two services.
    from app.services.credits import grant_monthly_credits

    grant_monthly_credits(db, tenant_id, entitlement.plan_code)
    return entitlement, subscription


def apply_plan(db: Session, tenant_id: str, plan_code: str, *, status: str = "ACTIVE", source: str = "PLAN") -> TenantEntitlement:
    """Move a tenant to a plan and rebuild the snapshot. The caller commits.

    If the new state no longer permits user live strategies (downgrade to a
    plan without ``exec.live``, or a non-ACTIVE status such as READ_ONLY),
    every active ``user_live`` config for the tenant is deactivated and
    audited. Upgrades and paid-to-paid changes keep active configs.
    """
    entitlement, subscription = provision_tenant_plan(db, tenant_id, plan_code)
    entitlement.status = status
    entitlement.source = source
    subscription.status = status
    if str(status or "").upper() != "ACTIVE":
        reason: str | None = "plan_inactive"
    elif not entitlement.live_execution_allowed or not has_feature(entitlement, "exec.live"):
        reason = "plan_downgrade"
    else:
        reason = None
    if reason is not None:
        from app.services.strategy_configs import deactivate_user_live_configs_for_tenant

        deactivate_user_live_configs_for_tenant(db, tenant_id, reason=reason)
    return entitlement


def _plan_payload(spec: PlanSpec) -> dict[str, Any]:
    return {
        "code": spec.code,
        "name": spec.name,
        "price_cents": spec.price_cents,
        "currency": spec.currency,
        "interval": spec.interval,
        "features": list(spec.features),
        "limits": dict(spec.limits),
    }


def public_plan_payload() -> list[dict[str, Any]]:
    return [
        _plan_payload(spec)
        for spec in sorted(PLAN_CATALOG.values(), key=lambda item: item.sort_order)
        if spec.is_public
    ]


def billing_plan_payload() -> list[dict[str, Any]]:
    """Plans offered on the billing page, including annual variants."""
    return [
        _plan_payload(spec)
        for spec in sorted(PLAN_CATALOG.values(), key=lambda item: item.sort_order)
        if spec.is_public or spec.code.endswith("_ANNUAL")
    ]


def tenant_plan_payload(db: Session, tenant_id: str) -> dict[str, Any]:
    """The one shape the UI and API read for plan state."""
    entitlement = db.get(TenantEntitlement, tenant_id)
    subscription = db.get(Subscription, tenant_id)
    plan_code = (entitlement.plan_code if entitlement else None) or (subscription.plan_code if subscription else None) or DEFAULT_PLAN_CODE
    spec = _spec(plan_code)
    plan_row = db.get(Plan, spec.code)
    features = json.loads(entitlement.features_json or "[]") if entitlement else list(spec.features)
    limits = json.loads(entitlement.limits_json or "{}") if entitlement else dict(spec.limits)
    return {
        "tenant_id": tenant_id,
        "plan": {
            "code": spec.code,
            "name": plan_row.name if plan_row else spec.name,
            "price_cents": plan_row.price_cents if plan_row else spec.price_cents,
            "currency": plan_row.currency if plan_row else spec.currency,
            "interval": plan_row.interval if plan_row else spec.interval,
        },
        "status": entitlement.status if entitlement else "ACTIVE",
        "source": entitlement.source if entitlement else "PLAN",
        "features": features,
        "limits": limits,
        "subscription": (
            {
                "status": subscription.status,
                "provider": subscription.provider,
                "seats": subscription.seats,
                "trial_ends_at": subscription.trial_ends_at.isoformat() if subscription.trial_ends_at else None,
                "current_period_end": subscription.current_period_end.isoformat() if subscription.current_period_end else None,
                "cancel_at_period_end": subscription.cancel_at_period_end,
            }
            if subscription
            else None
        ),
    }


def plans_in_database(db: Session) -> list[Plan]:
    return list(db.scalars(select(Plan).order_by(Plan.sort_order)).all())
