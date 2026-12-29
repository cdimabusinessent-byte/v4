"""Referral attribution and confirmation.

A referral becomes confirmed only after the invited account pays for a plan.
Confirmation grants the referrer bonus credits exactly once.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ReferralAttribution, ReferralCode, TenantEntitlement
from app.services.credits import grant_referral_bonus
from app.services.tenancy import set_database_tenant


def _now() -> datetime:
    return datetime.now(UTC)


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
    code_row = db.scalar(select(ReferralCode).where(ReferralCode.code == wanted, ReferralCode.status == "active"))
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
    db.commit()
    return int(granted or 0)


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


def reject_referral(db: Session, referred_tenant_id: str, reason: str) -> None:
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
