"""Plan and quota gates.

Every gate reads the stored ``TenantEntitlement`` snapshot, never the plan name
and never the browser. A tenant with no entitlement row predates plans (the
local desktop tenant); it is not gated, matching the older quota helpers.

Three exceptions carry the whole contract:

* :class:`PlanRequired` -> HTTP 402, code ``PLAN_REQUIRED``
* :class:`QuotaExceeded` -> HTTP 429, code ``QUOTA_EXCEEDED``
* :class:`SubscriptionInactive` -> HTTP 403, code ``SUBSCRIPTION_INACTIVE``
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import case, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import TenantEntitlement, UsageCounter
from app.services.plans import PLAN_CATALOG, has_feature, limits_for
from app.services.tenancy import TenantScope, set_database_tenant


class PlanRequired(PermissionError):
    def __init__(self, feature: str, required_plans: list[str]) -> None:
        super().__init__("This feature is not in your plan.")
        self.feature = feature
        self.required_plans = required_plans


class QuotaExceeded(PermissionError):
    def __init__(self, metric: str, limit: int, used: int, resets_at: datetime) -> None:
        super().__init__("This plan's limit for the current period is reached.")
        self.metric = metric
        self.limit = limit
        self.used = used
        self.resets_at = resets_at

    @property
    def retry_after_seconds(self) -> int:
        return max(1, int((self.resets_at - datetime.now(UTC)).total_seconds()))


class SubscriptionInactive(PermissionError):
    def __init__(self, status: str) -> None:
        super().__init__("Your subscription needs attention. Read access stays open.")
        self.status = status


def required_plans_for(feature: str) -> list[str]:
    return [
        code
        for code, spec in PLAN_CATALOG.items()
        if feature in spec.features and not code.endswith("_ANNUAL")
    ]


def _month_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    current = now or datetime.now(UTC)
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        resets = start.replace(year=start.year + 1, month=1)
    else:
        resets = start.replace(month=start.month + 1)
    return start, resets


def _entitlement(db: Session, scope: TenantScope) -> TenantEntitlement | None:
    return db.get(TenantEntitlement, scope.tenant_id)


def require_write_allowed(db: Session, scope: TenantScope) -> TenantEntitlement | None:
    """Refuse a write when the membership is read-only or suspended."""
    entitlement = _entitlement(db, scope)
    if entitlement is None:
        return None
    if str(entitlement.status or "ACTIVE").upper() != "ACTIVE":
        raise SubscriptionInactive(str(entitlement.status).upper())
    return entitlement


def require_user_live_strategy(db: Session, scope: TenantScope) -> TenantEntitlement:
    """Allow a user live strategy only on an active paid plan with live execution.

    Fail closed (docs/USER_STRATEGY_ON_MT5_PLAN.md, Phase 1): the gate passes
    only when the entitlement row exists, its status is ACTIVE,
    ``live_execution_allowed`` is true, and ``exec.live`` is in the features.
    A missing entitlement row is refused here; the local desktop tenant does
    not get user live strategies.
    """
    entitlement = _entitlement(db, scope)
    if entitlement is None:
        raise PlanRequired("exec.live", required_plans_for("exec.live"))
    if str(entitlement.status or "ACTIVE").upper() != "ACTIVE":
        raise SubscriptionInactive(str(entitlement.status).upper())
    if not entitlement.live_execution_allowed or not has_feature(entitlement, "exec.live"):
        raise PlanRequired("exec.live", required_plans_for("exec.live"))
    return entitlement


def require_advanced_customization(db: Session, scope: TenantScope) -> TenantEntitlement:
    """Allow advanced per-account customization only on an active paid plan.

    Fail closed (docs/ADVANCED_TRADER_CUSTOMIZATION_PLAN.md): paid plans
    (TRADER, DESK, ENTERPRISE) with ACTIVE status pass; PAPER and missing or
    inactive entitlements are refused.
    """
    entitlement = _entitlement(db, scope)
    if entitlement is None:
        raise PlanRequired("exec.live", required_plans_for("exec.live"))
    if str(entitlement.status or "ACTIVE").upper() != "ACTIVE":
        raise SubscriptionInactive(str(entitlement.status).upper())
    if str(entitlement.plan_code or "").upper() not in {"TRADER", "DESK", "ENTERPRISE"}:
        raise PlanRequired("exec.live", ["TRADER", "DESK", "ENTERPRISE"])
    return entitlement


def require_feature(db: Session, scope: TenantScope, feature: str) -> TenantEntitlement | None:
    """Refuse a locked feature for this tenant's plan."""
    entitlement = _entitlement(db, scope)
    if entitlement is None:
        return None
    if not has_feature(entitlement, feature):
        raise PlanRequired(feature, required_plans_for(feature))
    return entitlement


def _limits(entitlement: TenantEntitlement) -> dict[str, int]:
    try:
        raw = json.loads(entitlement.limits_json or "{}")
    except ValueError:
        raw = {}
    if not raw:
        # Same fallback as the feature list: an old row uses its plan's limits.
        return limits_for(entitlement.plan_code)
    return {key: int(value) for key, value in raw.items() if isinstance(value, (int, float))}


def require_quota(db: Session, scope: TenantScope, metric: str, amount: int = 1) -> None:
    """Refuse a metered action when the period limit is reached. Read only."""
    entitlement = _entitlement(db, scope)
    if entitlement is None:
        return
    limit = _limits(entitlement).get(metric, 0)
    if limit <= 0:
        return
    period_start, resets_at = _month_window()
    used = db.scalar(
        select(UsageCounter.count).where(
            UsageCounter.tenant_id == scope.tenant_id,
            UsageCounter.metric == metric,
            UsageCounter.period_start == period_start,
        )
    ) or 0
    if used + amount > limit:
        raise QuotaExceeded(metric, limit, int(used), resets_at)


def consume_quota(db: Session, scope: TenantScope, metric: str, amount: int = 1) -> int:
    """Increment the period counter. The caller commits."""
    period_start, _ = _month_window()
    row = db.get(UsageCounter, {"tenant_id": scope.tenant_id, "metric": metric, "period_start": period_start})
    if row is None:
        row = UsageCounter(tenant_id=scope.tenant_id, metric=metric, period_start=period_start, count=0)
        db.add(row)
    row.count = int(row.count or 0) + max(0, amount)
    db.flush()
    return row.count


def consume_quota_atomically(
    db: Session,
    scope: TenantScope,
    metric: str,
    limit: int,
    amount: int = 1,
) -> tuple[bool, int, datetime]:
    """Reserve ``amount`` in the period counter only when it stays within ``limit``.

    One conditional UPDATE does the check and the increment, so two parallel
    requests cannot both pass the limit. Commits on success; rolls back on
    refusal. Returns ``(allowed, used, resets_at)``.
    """
    set_database_tenant(db, scope.tenant_id)
    period_start, resets_at = _month_window()
    amount = max(0, amount)
    key = {"tenant_id": scope.tenant_id, "metric": metric, "period_start": period_start}
    if db.get(UsageCounter, key) is None:
        db.add(UsageCounter(tenant_id=scope.tenant_id, metric=metric, period_start=period_start, count=0))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
    statement = update(UsageCounter).where(
        UsageCounter.tenant_id == scope.tenant_id,
        UsageCounter.metric == metric,
        UsageCounter.period_start == period_start,
    )
    if limit > 0:
        statement = statement.where(UsageCounter.count + amount <= limit)
    result = db.execute(
        statement.values(count=UsageCounter.count + amount, updated_at=datetime.now(UTC))
    )
    if result.rowcount == 0:
        db.rollback()
        used = db.scalar(
            select(UsageCounter.count).where(
                UsageCounter.tenant_id == scope.tenant_id,
                UsageCounter.metric == metric,
                UsageCounter.period_start == period_start,
            )
        ) or 0
        return False, int(used), resets_at
    db.commit()
    used = db.scalar(
        select(UsageCounter.count).where(
            UsageCounter.tenant_id == scope.tenant_id,
            UsageCounter.metric == metric,
            UsageCounter.period_start == period_start,
        )
    ) or 0
    return True, int(used), resets_at


def refund_quota(db: Session, scope: TenantScope, metric: str, amount: int = 1) -> None:
    """Give back a reservation when the metered action fails. Commits."""
    set_database_tenant(db, scope.tenant_id)
    period_start, _ = _month_window()
    amount = max(0, amount)
    db.execute(
        update(UsageCounter)
        .where(
            UsageCounter.tenant_id == scope.tenant_id,
            UsageCounter.metric == metric,
            UsageCounter.period_start == period_start,
        )
        .values(
            count=case((UsageCounter.count >= amount, UsageCounter.count - amount), else_=0),
            updated_at=datetime.now(UTC),
        )
    )
    db.commit()


def usage_for(db: Session, scope: TenantScope, metric: str) -> dict[str, int | str]:
    """Current use, limit and reset time, for the billing screen."""
    entitlement = _entitlement(db, scope)
    limit = _limits(entitlement).get(metric, 0) if entitlement else 0
    period_start, resets_at = _month_window()
    used = db.scalar(
        select(UsageCounter.count).where(
            UsageCounter.tenant_id == scope.tenant_id,
            UsageCounter.metric == metric,
            UsageCounter.period_start == period_start,
        )
    ) or 0
    return {"metric": metric, "used": int(used), "limit": int(limit), "resets_at": resets_at.isoformat()}
