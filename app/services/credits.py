"""Credit cost configuration and enforcement for the membership product.

This module is the single source of truth for credit costs, bucket shares and
top-up packs. Costs are config, not database data, so they can change without
a migration. It also holds the server-side enforcement functions.

The browser never writes a balance. Every change goes through these functions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import CreditBucket, CreditTransaction
from app.services.tenancy import TenantScope, set_database_tenant

# The four credit buckets. Each maps to one section of the project.
BUCKETS: Final[tuple[str, ...]] = (
    "trading",
    "companion",
    "learning",
    "research",
)

# Share of the monthly base allowance per bucket (must sum to 1.0).
BUCKET_SHARES: Final[dict[str, float]] = {
    "trading": 0.40,
    "companion": 0.30,
    "learning": 0.20,
    "research": 0.10,
}

# Monthly base credits granted per plan code.
MONTHLY_CREDITS: Final[dict[str, int]] = {
    "PAPER": 100,
    "TRADER": 1000,
    "DESK": 6000,
    "ENTERPRISE": 0,  # custom, set per contract
}

# Top-up packs. Minimum purchase is 500 cents ($5).
TOPUP_PACKS: Final[tuple[dict[str, int | str], ...]] = (
    {"code": "small", "price_cents": 500, "credits": 250},
    {"code": "medium", "price_cents": 1000, "credits": 550},
    {"code": "large", "price_cents": 2000, "credits": 1200},
)

# Action -> (bucket, cost). Cost 0 means the action is free.
CREDIT_COSTS: Final[dict[str, tuple[str, int]]] = {
    # Trading bucket
    "paper_cycle_run": ("trading", 5),
    "signal_process": ("trading", 10),
    "position_entry": ("trading", 15),
    "live_order_submit": ("trading", 25),
    "automation_tick": ("trading", 3),
    "market_snapshot_refresh": ("trading", 1),
    "journal_export": ("research", 5),
    # Companion bucket
    "companion_question": ("companion", 1),
    "companion_stream": ("companion", 2),
    "companion_voice_turn": ("companion", 8),
    "companion_context_refresh": ("companion", 0),
    # Learning bucket
    "lesson_view": ("learning", 1),
    "quiz_attempt": ("learning", 2),
    "course_progress_save": ("learning", 0),
    "course_module_complete": ("learning", 0),
    # Research bucket
    "backtest_single": ("research", 10),
    "backtest_portfolio": ("research", 25),
    "market_intelligence_refresh": ("research", 3),
    "strategy_scorecard_view": ("research", 2),
    # Never charged
    "position_close": ("trading", 0),
    "stop_adjust": ("trading", 0),
    "emergency_halt": ("trading", 0),
    "privacy_request": ("trading", 0),
    "read_request": ("trading", 0),
}

TOPUP_MIN_CENTS: Final[int] = 500


class CreditsExhausted(PermissionError):
    """Raised when a bucket cannot cover the requested cost."""

    def __init__(
        self,
        bucket: str,
        cost: int,
        balance: int,
        resets_at: datetime,
        topup_min_cents: int = TOPUP_MIN_CENTS,
    ) -> None:
        super().__init__("This bucket has no credits left for the action.")
        self.bucket = bucket
        self.cost = cost
        self.balance = balance
        self.resets_at = resets_at
        self.topup_min_cents = topup_min_cents

    @property
    def retry_after_seconds(self) -> int:
        return max(1, int((self.resets_at - datetime.now(UTC)).total_seconds()))


@dataclass(frozen=True, slots=True)
class CreditCost:
    bucket: str
    cost: int


def cost_for(action: str) -> CreditCost:
    """Return the bucket and cost for one action.

    Unknown actions cost nothing, so a new endpoint cannot accidentally
    block users until it is added to the table above.
    """
    bucket, cost = CREDIT_COSTS.get(action, ("trading", 0))
    return CreditCost(bucket=bucket, cost=cost)


def monthly_credits_for(plan_code: str) -> int:
    return MONTHLY_CREDITS.get((plan_code or "").strip().upper(), 0)


def base_credits_by_bucket(plan_code: str) -> dict[str, int]:
    """Split the monthly allowance into buckets by the fixed shares."""
    total = monthly_credits_for(plan_code)
    result: dict[str, int] = {}
    for bucket in BUCKETS:
        result[bucket] = int(total * BUCKET_SHARES[bucket])
    # Give any rounding remainder to the trading bucket.
    remainder = total - sum(result.values())
    result["trading"] += remainder
    return result


def _month_window(now: datetime | None = None) -> tuple[datetime, datetime]:
    current = now or datetime.now(UTC)
    start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        resets = start.replace(year=start.year + 1, month=1)
    else:
        resets = start.replace(month=start.month + 1)
    return start, resets


def bucket_row(db: Session, scope: TenantScope, bucket: str) -> CreditBucket | None:
    return db.get(CreditBucket, {"tenant_id": scope.tenant_id, "bucket": bucket})


def balance(db: Session, scope: TenantScope, bucket: str) -> int:
    """Read the current balance for one bucket. Read only."""
    set_database_tenant(db, scope.tenant_id)
    row = bucket_row(db, scope, bucket)
    return int(row.balance) if row is not None else 0


def balances(db: Session, scope: TenantScope) -> dict[str, int]:
    """Read all bucket balances for a tenant."""
    set_database_tenant(db, scope.tenant_id)
    result = {bucket: 0 for bucket in BUCKETS}
    rows = db.scalars(
        select(CreditBucket).where(CreditBucket.tenant_id == scope.tenant_id)
    ).all()
    for row in rows:
        if row.bucket in result:
            result[row.bucket] = int(row.balance or 0)
    return result


def require_credits(db: Session, scope: TenantScope, bucket: str, cost: int) -> None:
    """Raise CreditsExhausted when the bucket cannot cover the cost. Read only.

    A tenant without a bucket row is not gated, so legacy and free tenants
    stay open until credits are provisioned for them.
    """
    if cost <= 0:
        return
    set_database_tenant(db, scope.tenant_id)
    row = bucket_row(db, scope, bucket)
    if row is None:
        return
    current = int(row.balance or 0)
    if current < cost:
        _, resets_at = _month_window()
        raise CreditsExhausted(bucket, cost, current, resets_at, TOPUP_MIN_CENTS)


def _ensure_bucket_row(db: Session, scope: TenantScope, bucket: str) -> CreditBucket:
    set_database_tenant(db, scope.tenant_id)
    row = db.get(CreditBucket, {"tenant_id": scope.tenant_id, "bucket": bucket})
    if row is None:
        row = CreditBucket(tenant_id=scope.tenant_id, bucket=bucket, balance=0)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            row = db.get(CreditBucket, {"tenant_id": scope.tenant_id, "bucket": bucket})
            if row is None:
                raise
    return row


def consume_credits(
    db: Session,
    scope: TenantScope,
    bucket: str,
    cost: int,
    reason: str,
    ref_id: str | None = None,
) -> int:
    """Decrement a bucket atomically. Returns the new balance.

    Raises CreditsExhausted when the bucket cannot cover the cost.
    Commits on success. Refunds are the caller's job on failure.
    """
    cost = max(0, int(cost))
    if cost == 0:
        return balance(db, scope, bucket)

    set_database_tenant(db, scope.tenant_id)
    if bucket_row(db, scope, bucket) is None:
        return 0
    require_credits(db, scope, bucket, cost)

    set_database_tenant(db, scope.tenant_id)
    _ensure_bucket_row(db, scope, bucket)

    result = db.execute(
        update(CreditBucket)
        .where(
            CreditBucket.tenant_id == scope.tenant_id,
            CreditBucket.bucket == bucket,
            CreditBucket.balance >= cost,
        )
        .values(balance=CreditBucket.balance - cost, updated_at=datetime.now(UTC))
    )
    if result.rowcount == 0:
        db.rollback()
        current = balance(db, scope, bucket)
        _, resets_at = _month_window()
        raise CreditsExhausted(bucket, cost, current, resets_at, TOPUP_MIN_CENTS)

    db.commit()
    new_balance = balance(db, scope, bucket)

    transaction = CreditTransaction(
        tenant_id=scope.tenant_id,
        user_id=scope.actor_user_id,
        bucket=bucket,
        amount=-cost,
        reason=reason,
        ref_id=ref_id,
    )
    db.add(transaction)
    db.commit()
    return new_balance


def refund_credits(
    db: Session,
    scope: TenantScope,
    bucket: str,
    cost: int,
    reason: str,
    ref_id: str | None = None,
) -> int:
    """Give back credits when a metered action fails. Returns the new balance."""
    cost = max(0, int(cost))
    if cost == 0:
        return balance(db, scope, bucket)

    set_database_tenant(db, scope.tenant_id)
    _ensure_bucket_row(db, scope, bucket)

    db.execute(
        update(CreditBucket)
        .where(
            CreditBucket.tenant_id == scope.tenant_id,
            CreditBucket.bucket == bucket,
        )
        .values(balance=CreditBucket.balance + cost, updated_at=datetime.now(UTC))
    )
    db.commit()
    new_balance = balance(db, scope, bucket)

    transaction = CreditTransaction(
        tenant_id=scope.tenant_id,
        user_id=scope.actor_user_id,
        bucket=bucket,
        amount=cost,
        reason=reason,
        ref_id=ref_id,
    )
    db.add(transaction)
    db.commit()
    return new_balance


def _grant(
    db: Session,
    tenant_id: str,
    bucket: str,
    credits: int,
    reason: str,
    ref_id: str | None = None,
) -> int:
    """Add credits to one bucket. Returns the new balance."""
    credits = max(0, int(credits))
    if credits == 0:
        return 0

    set_database_tenant(db, tenant_id)
    row = db.get(CreditBucket, {"tenant_id": tenant_id, "bucket": bucket})
    if row is None:
        row = CreditBucket(tenant_id=tenant_id, bucket=bucket, balance=credits)
        db.add(row)
    else:
        row.balance = int(row.balance or 0) + credits
        row.updated_at = datetime.now(UTC)
    db.flush()

    transaction = CreditTransaction(
        tenant_id=tenant_id,
        user_id=None,
        bucket=bucket,
        amount=credits,
        reason=reason,
        ref_id=ref_id,
    )
    db.add(transaction)
    db.commit()
    return int(row.balance)


def used_this_month(db: Session, tenant_id: str) -> dict[str, int]:
    """Credits consumed in the current month, per bucket."""
    set_database_tenant(db, tenant_id)
    start, _ = _month_window()
    result = {bucket: 0 for bucket in BUCKETS}
    for row in db.scalars(
        select(CreditTransaction).where(
            CreditTransaction.tenant_id == tenant_id,
            CreditTransaction.created_at >= start,
        )
    ).all():
        if int(row.amount or 0) < 0 and row.bucket in result:
            result[row.bucket] += -int(row.amount)
    return result


def grant_monthly_credits(
    db: Session,
    tenant_id: str,
    plan_code: str,
    ref_id: str | None = None,
) -> dict[str, int]:
    """Grant the monthly base allowance for a plan. Returns new balances.

    Idempotent within one period: a repeated call for the same plan and
    period does not grant credits a second time.
    """
    plan_code = (plan_code or "").strip().upper()
    credits = base_credits_by_bucket(plan_code)
    if ref_id is None:
        start, _ = _month_window()
        ref_id = f"monthly:{plan_code}:{start.date().isoformat()}"
    set_database_tenant(db, tenant_id)
    existing = db.scalar(
        select(CreditTransaction).where(
            CreditTransaction.tenant_id == tenant_id,
            CreditTransaction.reason == "monthly_grant",
            CreditTransaction.ref_id == str(ref_id),
        )
    )
    if existing is not None:
        result: dict[str, int] = {}
        for bucket in BUCKETS:
            row = db.get(CreditBucket, {"tenant_id": tenant_id, "bucket": bucket})
            result[bucket] = int(row.balance) if row is not None else 0
        return result
    result = {}
    for bucket in BUCKETS:
        result[bucket] = _grant(db, tenant_id, bucket, credits[bucket], "monthly_grant", ref_id=ref_id)
    return result


def grant_topup(
    db: Session, tenant_id: str, bucket: str, credits: int, pack_id: str | None = None
) -> int:
    """Grant credits from a paid top-up pack. Returns the new balance.

    Idempotent when ``pack_id`` is given: a repeated call with the same pack
    id does not grant credits a second time.
    """
    set_database_tenant(db, tenant_id)
    if pack_id is not None:
        existing = db.scalar(
            select(CreditTransaction).where(
                CreditTransaction.tenant_id == tenant_id,
                CreditTransaction.reason == "topup",
                CreditTransaction.ref_id == str(pack_id),
            )
        )
        if existing is not None:
            set_database_tenant(db, tenant_id)
            row = db.get(CreditBucket, {"tenant_id": tenant_id, "bucket": bucket})
            return int(row.balance) if row is not None else 0
    return _grant(db, tenant_id, bucket, credits, "topup", ref_id=pack_id)


def grant_referral_bonus(
    db: Session,
    tenant_id: str,
    bucket: str = "general",
    credits: int = 100,
    ref_id: str | None = None,
) -> int:
    """Grant credits from a confirmed referral. Returns the new balance.

    A ``general`` bonus is split across the four buckets by the usual shares.
    The referrer may also choose one bucket at claim time.

    Idempotent when ``ref_id`` is given: a repeated call with the same key
    does not grant credits a second time.
    """
    bucket = (bucket or "general").strip().lower()
    credits = max(0, int(credits))
    if credits == 0:
        return 0
    set_database_tenant(db, tenant_id)
    if ref_id is not None:
        existing = db.scalar(
            select(CreditTransaction).where(
                CreditTransaction.tenant_id == tenant_id,
                CreditTransaction.reason == "referral",
                CreditTransaction.ref_id == str(ref_id),
            )
        )
        if existing is not None:
            # Already granted for this referral key.
            return 0
    if bucket == "general":
        amounts: dict[str, int] = {}
        for item in BUCKETS:
            amounts[item] = int(credits * BUCKET_SHARES[item])
        remainder = credits - sum(amounts.values())
        amounts["trading"] += remainder
        granted = 0
        for item in BUCKETS:
            if amounts[item] > 0:
                _grant(db, tenant_id, item, amounts[item], "referral", ref_id=ref_id)
                granted += amounts[item]
        return granted
    return _grant(db, tenant_id, bucket, credits, "referral", ref_id=ref_id)


def confirm_referral_bonus(
    db: Session,
    referrer_tenant_id: str,
    *,
    referred_tenant_id: str | None = None,
    invoice_id: str | None = None,
    bucket: str = "general",
    credits: int = 100,
) -> int:
    """Confirm a paid referral and grant the bonus once.

    Delegates to the referral service when a referred tenant is known, so
    attribution state stays in one place.
    """
    if referred_tenant_id is not None:
        from app.services.referrals import confirm_paid_referral

        return confirm_paid_referral(
            db,
            referred_tenant_id,
            invoice_id=invoice_id,
            bucket=bucket,
            credits=credits,
        )
    key = invoice_id or f"referral:{referrer_tenant_id}"
    return grant_referral_bonus(db, referrer_tenant_id, bucket, credits, ref_id=key)


# Common aliases for callers and tests.
confirm_referral = confirm_referral_bonus
confirm_paid_referral = confirm_referral_bonus
referral_confirmed = confirm_referral_bonus
