"""Referral attribution and confirmation.

A referral becomes confirmed only after the invited account pays for a plan.
Confirmation grants the referrer bonus credits exactly once.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import ReferralAttribution, ReferralCode, ReferralReward, TenantEntitlement
from app.services.credits import grant_referral_bonus
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

REFERRAL_TARGET = 10
REFERRAL_REWARD_PERCENT = 10
REFERRAL_REFUND_WINDOW_DAYS = 30
REFERRAL_REWARD_EXPIRY_DAYS = 365
REFERRAL_TERMS_VERSION = "2026-12-30"
REFERRAL_TERMS_TEXT = (
    "Paid referrals only. A referral confirms after the invited account pays for a "
    "paid plan. Self-referrals are refused. Each confirmed referral grants 100 bonus "
    "credits. At 10 confirmed referrals the referrer earns one 10% discount on the "
    "next membership renewal. The reward lasts 365 days and does not stack with other "
    "discounts. Refunds, chargebacks or reversed payments inside the 30-day refund "
    "window can reject a referral before confirmation. Rewards have no cash value "
    "and cannot be transferred."
)


def _now() -> datetime:
    return datetime.now(UTC)


def _set_referral_lookup(db: Session, code: str) -> None:
    """Allow one exact referral-code lookup during signup under RLS."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT set_config('app.referral_code', :code, true)"),
            {"code": code},
        )


def _clear_referral_lookup(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.referral_code', '', true)"))


def create_referral_code(db: Session, tenant_id: str, user_id: int | None = None) -> str:
    """Return the tenant's active referral code, creating one when needed."""
    set_database_tenant(db, tenant_id)
    existing = db.scalar(
        select(ReferralCode).where(
            ReferralCode.tenant_id == tenant_id,
            ReferralCode.status == "active",
        )
    )
    if existing is not None:
        return str(existing.code)
    code = secrets.token_urlsafe(8).replace("-", "").replace("_", "")[:12]
    row = ReferralCode(tenant_id=tenant_id, user_id=user_id, code=code, status="active")
    db.add(row)
    db.commit()
    return code


def attribute_referral(
    db: Session,
    *,
    code: str,
    referred_tenant_id: str,
    referred_user_id: int | None = None,
    referred_email: str | None = None,
) -> ReferralAttribution | None:
    """Create a pending attribution when a valid code is used at sign-up."""
    wanted = (code or "").strip()
    if not wanted:
        return None
    set_database_tenant(db, referred_tenant_id)
    _set_referral_lookup(db, wanted)
    try:
        code_row = db.scalar(select(ReferralCode).where(ReferralCode.code == wanted, ReferralCode.status == "active"))
    finally:
        _clear_referral_lookup(db)
    if code_row is None:
        return None
    if code_row.tenant_id == referred_tenant_id:
        return None  # no self-referral
    # One account is attributed once.
    existing = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant_id,
            ReferralAttribution.referred_user_id == referred_user_id,
        )
    )
    if existing is not None:
        return existing
    attribution = ReferralAttribution(
        referrer_tenant_id=code_row.tenant_id,
        referrer_user_id=code_row.user_id,
        referred_tenant_id=referred_tenant_id,
        referred_user_id=referred_user_id,
        code=wanted,
        status="pending",
        signed_up_at=_now(),
    )
    db.add(attribution)
    db.commit()
    return attribution


def referrer_for_referred_tenant(db: Session, referred_tenant_id: str) -> str | None:
    set_database_tenant(db, referred_tenant_id)
    row = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant_id,
            ReferralAttribution.status == "pending",
        )
    )
    return str(row.referrer_tenant_id) if row is not None else None


def confirm_paid_referral(
    db: Session,
    referred_tenant_id: str,
    *,
    invoice_id: str | None = None,
    bucket: str = "general",
    credits: int = 100,
) -> int:
    """Confirm a pending referral after a paid invoice and grant the bonus once."""
    previous_tenant = db.info.get("tenant_id")
    restore_tenant = previous_tenant or referred_tenant_id
    set_database_tenant(db, referred_tenant_id)
    try:
        attribution = db.scalar(
            select(ReferralAttribution).where(
                ReferralAttribution.referred_tenant_id == referred_tenant_id,
                ReferralAttribution.status == "pending",
            )
        )
        if attribution is None:
            return 0
        # Only paid plans confirm a referral.
        entitlement = db.get(TenantEntitlement, referred_tenant_id)
        if entitlement is not None and str(getattr(entitlement, "plan_code", "")).upper() == "PAPER":
            return 0
        attribution.status = "confirmed"
        attribution.first_invoice_id = invoice_id or attribution.first_invoice_id
        attribution.confirmed_at = _now()
        db.add(attribution)
        db.flush()
        key = invoice_id or f"referral:{attribution.id}"
        granted = grant_referral_bonus(
            db,
            str(attribution.referrer_tenant_id),
            bucket,
            credits,
            ref_id=key,
        )
        # The credit grant switches to the referrer tenant. Earn the renewal
        # reward in the same transaction, then restore the caller's tenant so
        # the webhook row stays visible.
        set_database_tenant(db, str(attribution.referrer_tenant_id))
        reward_before = _latest_reward(db, str(attribution.referrer_tenant_id))
        reward = _ensure_reward(
            db,
            str(attribution.referrer_tenant_id),
            user_id=attribution.referrer_user_id,
        )
        if reward is not None and reward_before is None:
            record_tenant_audit(
                db,
                TenantScope(
                    tenant_id=str(attribution.referrer_tenant_id),
                    actor_user_id=attribution.referrer_user_id,
                ),
                action="referral.reward_earned",
                resource_type="referral_reward",
                resource_id=reward.id,
                details={"confirmed_referrals": REFERRAL_TARGET, "percent": REFERRAL_REWARD_PERCENT},
                commit=False,
            )
        set_database_tenant(db, restore_tenant)
        record_tenant_audit(
            db,
            TenantScope(
                tenant_id=referred_tenant_id,
                actor_user_id=attribution.referred_user_id,
            ),
            action="referral.confirmed",
            resource_type="referral_attribution",
            resource_id=attribution.id,
            details={"invoice_id": invoice_id, "referrer_tenant_id": str(attribution.referrer_tenant_id)},
            commit=False,
        )
        db.commit()
        return int(granted or 0)
    except Exception:
        db.rollback()
        raise
    finally:
        if db.info.get("tenant_id") != restore_tenant:
            set_database_tenant(db, restore_tenant)


def _reward_row(row: ReferralReward) -> dict[str, Any]:
    return {
        "id": row.id,
        "percent": int(row.percent or 0),
        "status": row.status,
        "earned_at": row.earned_at.isoformat() if row.earned_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "applied_at": row.applied_at.isoformat() if row.applied_at else None,
        "applied_invoice_id": row.applied_invoice_id,
    }


def _expire_rewards(db: Session, tenant_id: str, now: datetime | None = None) -> None:
    stamp = now or _now()
    rows = db.scalars(
        select(ReferralReward).where(
            ReferralReward.tenant_id == tenant_id,
            ReferralReward.status == "earned",
        )
    ).all()
    changed = False
    for row in rows:
        expires = row.expires_at
        if expires is not None:
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if expires <= stamp:
                row.status = "expired"
                db.add(row)
                record_tenant_audit(
                    db,
                    TenantScope(tenant_id=tenant_id, actor_user_id=row.user_id),
                    action="referral.reward_expired",
                    resource_type="referral_reward",
                    resource_id=row.id,
                    details={"expired_at": stamp.isoformat()},
                    commit=False,
                )
                changed = True
    if changed:
        db.commit()


def _latest_reward(db: Session, tenant_id: str) -> ReferralReward | None:
    return db.scalar(
        select(ReferralReward)
        .where(ReferralReward.tenant_id == tenant_id)
        .order_by(ReferralReward.id.desc())
        .limit(1)
    )


def _ensure_reward(
    db: Session,
    tenant_id: str,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
) -> ReferralReward | None:
    """Create the one 10% reward when confirmed referrals reach the target.

    One reward per referrer tenant: the first 10 confirmed referrals earn it.
    A second call never creates a second row.
    """
    set_database_tenant(db, tenant_id)
    existing = _latest_reward(db, tenant_id)
    if existing is not None:
        return existing
    confirmed = db.scalar(
        select(func.count(ReferralAttribution.id)).where(
            ReferralAttribution.referrer_tenant_id == tenant_id,
            ReferralAttribution.status == "confirmed",
        )
    ) or 0
    if int(confirmed) < REFERRAL_TARGET:
        return None
    stamp = now or _now()
    from datetime import timedelta

    row = ReferralReward(
        tenant_id=tenant_id,
        user_id=user_id,
        percent=REFERRAL_REWARD_PERCENT,
        status="earned",
        earned_at=stamp,
        expires_at=stamp + timedelta(days=REFERRAL_REWARD_EXPIRY_DAYS),
    )
    db.add(row)
    db.flush()
    return row


def earned_reward(db: Session, tenant_id: str) -> dict[str, Any] | None:
    """Return the usable earned reward for one tenant, or None."""
    set_database_tenant(db, tenant_id)
    _expire_rewards(db, tenant_id)
    row = db.scalar(
        select(ReferralReward)
        .where(
            ReferralReward.tenant_id == tenant_id,
            ReferralReward.status == "earned",
        )
        .order_by(ReferralReward.id.asc())
        .limit(1)
    )
    return _reward_row(row) if row is not None else None


def mark_reward_applied(db: Session, tenant_id: str, invoice_id: str) -> bool:
    """Mark the earned reward applied to one paid invoice. Idempotent."""
    set_database_tenant(db, tenant_id)
    _expire_rewards(db, tenant_id)
    if invoice_id:
        existing = db.scalar(
            select(ReferralReward).where(ReferralReward.applied_invoice_id == invoice_id)
        )
        if existing is not None:
            return False
    row = db.scalar(
        select(ReferralReward)
        .where(
            ReferralReward.tenant_id == tenant_id,
            ReferralReward.status == "earned",
        )
        .order_by(ReferralReward.id.asc())
        .limit(1)
    )
    if row is None:
        return False
    row.status = "applied"
    row.applied_at = _now()
    row.applied_invoice_id = invoice_id or None
    db.add(row)
    record_tenant_audit(
        db,
        TenantScope(tenant_id=tenant_id, actor_user_id=row.user_id),
        action="referral.reward_applied",
        resource_type="referral_reward",
        resource_id=row.id,
        details={"invoice_id": invoice_id, "percent": row.percent},
        commit=False,
    )
    db.commit()
    return True


def reward_discount_cents(price_cents: int, percent: int) -> int:
    """Price after the referral reward, never negative."""
    base = max(0, int(price_cents))
    pct = max(0, min(int(percent), REFERRAL_REWARD_PERCENT))
    return max(0, base - (base * pct) // 100)


def referral_summary(db: Session, tenant_id: str) -> dict[str, int]:
    """Return referral counts for one referrer tenant."""
    set_database_tenant(db, tenant_id)
    rows = db.scalars(
        select(ReferralAttribution).where(ReferralAttribution.referrer_tenant_id == tenant_id)
    ).all()
    return {
        "total": len(rows),
        "pending": sum(1 for row in rows if row.status == "pending"),
        "confirmed": sum(1 for row in rows if row.status == "confirmed"),
        "rejected": sum(1 for row in rows if row.status == "rejected"),
    }


def referral_progress(db: Session, tenant_id: str) -> dict[str, Any]:
    """Return counts, progress toward the target and the reward state."""
    counts = referral_summary(db, tenant_id)
    confirmed = int(counts["confirmed"])
    left = max(0, REFERRAL_TARGET - confirmed)
    percent = min(100, int(round(confirmed / REFERRAL_TARGET * 100))) if REFERRAL_TARGET else 0
    set_database_tenant(db, tenant_id)
    _expire_rewards(db, tenant_id)
    _ensure_reward(db, tenant_id)
    reward = _latest_reward(db, tenant_id)
    return {
        **counts,
        "target": REFERRAL_TARGET,
        "left": left,
        "progress_percent": percent,
        "reward_percent": REFERRAL_REWARD_PERCENT,
        "reward_status": reward.status if reward is not None else "locked",
        "reward_available": bool(reward is not None and reward.status == "earned"),
        "reward": _reward_row(reward) if reward is not None else None,
    }


def referral_list(db: Session, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """List the referrer's attributions without exposing another user's email."""
    set_database_tenant(db, tenant_id)
    rows = db.scalars(
        select(ReferralAttribution)
        .where(ReferralAttribution.referrer_tenant_id == tenant_id)
        .order_by(ReferralAttribution.created_at.desc(), ReferralAttribution.id.desc())
        .limit(max(1, min(int(limit), 200)))
    ).all()
    return [
        {
            "id": row.id,
            "label": f"Referred account #{row.id}",
            "status": row.status,
            "signed_up_at": row.signed_up_at.isoformat() if row.signed_up_at else None,
            "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def referral_terms() -> dict[str, Any]:
    """Return the current referral terms shown by the API and billing page."""
    return {
        "version": REFERRAL_TERMS_VERSION,
        "text": REFERRAL_TERMS_TEXT,
        "target": REFERRAL_TARGET,
        "reward_percent": REFERRAL_REWARD_PERCENT,
        "refund_window_days": REFERRAL_REFUND_WINDOW_DAYS,
        "reward_expiry_days": REFERRAL_REWARD_EXPIRY_DAYS,
    }


def reject_referral(db: Session, referred_tenant_id: str, reason: str) -> None:
    set_database_tenant(db, referred_tenant_id)
    attribution = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant_id,
            ReferralAttribution.status == "pending",
        )
    )
    if attribution is None:
        return
    attribution.status = "rejected"
    attribution.rejected_reason = (reason or "")[:120]
    db.add(attribution)
    record_tenant_audit(
        db,
        TenantScope(
            tenant_id=referred_tenant_id,
            actor_user_id=attribution.referred_user_id,
        ),
        action="referral.rejected",
        resource_type="referral_attribution",
        resource_id=attribution.id,
        details={"reason": attribution.rejected_reason},
        commit=False,
    )
    db.commit()


# Aliases
confirm_referral = confirm_paid_referral
confirm_referral_bonus = confirm_paid_referral
confirm_paid_referral_bonus = confirm_paid_referral
referral_confirmed = confirm_paid_referral
