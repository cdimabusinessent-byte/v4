"""Referral attribution and confirmation.

A referral becomes confirmed only after the invited account pays for a plan.
Confirmation grants the referrer bonus credits exactly once.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import ReferralAttribution, ReferralCode, TenantEntitlement
from app.services.credits import grant_referral_bonus
from app.services.tenancy import set_database_tenant

REFERRAL_TARGET = 10
REFERRAL_REWARD_PERCENT = 10
REFERRAL_REFUND_WINDOW_DAYS = 30
REFERRAL_REWARD_EXPIRY_DAYS = 365
REFERRAL_TERMS_VERSION = "2026-12-30"
REFERRAL_TERMS_TEXT = (
    "Paid referrals only. A referral confirms after the invited account pays for a "
    "paid plan. Self-referrals are refused. Each confirmed referral currently "
    "grants 100 bonus credits. Planned and not active yet: the 30-day refund "
    "window and refund or chargeback rejection, and a 10% renewal reward after "
    "10 confirmed referrals. Rewards have no cash value and cannot be transferred."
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
        # The credit grant switches to the referrer tenant. Restore the
        # caller's tenant before the final commit so the webhook row stays
        # visible.
        set_database_tenant(db, restore_tenant)
        db.commit()
        return int(granted or 0)
    except Exception:
        db.rollback()
        raise
    finally:
        if db.info.get("tenant_id") != restore_tenant:
            set_database_tenant(db, restore_tenant)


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
    """Return counts plus read-only progress toward the 10-referral target."""
    counts = referral_summary(db, tenant_id)
    confirmed = int(counts["confirmed"])
    left = max(0, REFERRAL_TARGET - confirmed)
    percent = min(100, int(round(confirmed / REFERRAL_TARGET * 100))) if REFERRAL_TARGET else 0
    return {
        **counts,
        "target": REFERRAL_TARGET,
        "left": left,
        "progress_percent": percent,
        "reward_percent": REFERRAL_REWARD_PERCENT,
        "reward_status": "planned",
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
    db.commit()


# Aliases
confirm_referral = confirm_paid_referral
confirm_referral_bonus = confirm_paid_referral
confirm_paid_referral_bonus = confirm_paid_referral
referral_confirmed = confirm_paid_referral
