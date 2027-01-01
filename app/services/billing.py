"""Billing state machine: checkout, portal, webhook inbox, trial and invoices.

The payment provider is the source of truth for money. This module is the
source of truth for access: only a verified webhook, a platform-operator grant,
or the trial and dunning job writes a subscription.

Flow of one payment:

1. ``start_checkout`` asks the provider for a hosted page and returns its link.
2. The customer pays on the provider's page. Card data never reaches Beacon.
3. The provider calls ``POST /api/billing/webhook/{provider}``.
4. ``record_webhook`` checks the signature, writes the event once, and applies
   it to the subscription and the entitlement snapshot.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import BillingWebhookEvent, CreditBucket, CreditPack, CreditTransaction, Invoice, Subscription, Tenant, TenantEntitlement
from app.services import billing_gateways as gateways
from app.services.notifications import notify
from app.services.plans import (
    DEFAULT_PLAN_CODE,
    PLAN_CATALOG,
    PLAN_NAMES,
    apply_plan,
    public_plan_payload,
    tenant_plan_payload,
)
from app.services.credits import BUCKETS as CREDIT_BUCKETS, TOPUP_PACKS, base_credits_by_bucket, grant_topup
from app.services.tenancy import set_database_tenant

Poster = Callable[..., Any]

DEFAULT_TRIAL_DAYS = 14
DEFAULT_DUNNING_GRACE_DAYS = 7

_PROVIDER_STATUS = {
    "ACTIVE": "ACTIVE",
    "TRIALING": "ACTIVE",
    "PAST_DUE": "ACTIVE",
    "UNPAID": "READ_ONLY",
    "INCOMPLETE_EXPIRED": "READ_ONLY",
    "CANCELED": "ACTIVE",
    "PAUSED": "READ_ONLY",
}


class BillingError(RuntimeError):
    """A billing request the caller must answer with a 4xx, not a 500."""


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _post(url: str, *, headers: dict[str, str], data: Any = None, json: Any = None, timeout: float = 10.0) -> Any:
    import requests

    return requests.post(url, headers=headers, data=data, json=json, timeout=timeout)


def _send(request: gateways.CheckoutRequest, settings: Any, poster: Poster | None = None) -> str:
    """Send one provider request and return the link it points at."""
    caller = poster or _post
    headers = dict(request.headers)
    if request.form:
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        answer = caller(
            request.url,
            headers=headers,
            data=urlencode(request.body),
            timeout=settings.request_timeout_seconds,
        )
    else:
        headers.setdefault("Content-Type", "application/json")
        answer = caller(
            request.url,
            headers=headers,
            json=request.body,
            timeout=settings.request_timeout_seconds,
        )
    if not getattr(answer, "ok", False):
        raise BillingError(
            f"The payment provider refused the request (HTTP {getattr(answer, 'status_code', '?')})."
        )
    try:
        payload = answer.json()
    except ValueError as exc:
        raise BillingError("The payment provider sent an answer that is not JSON.") from exc
    value: Any = payload
    for key in request.redirect_keys:
        value = value.get(key) if isinstance(value, dict) else None
    if not isinstance(value, str) or not value.startswith("http"):
        raise BillingError("The payment provider did not return a checkout link.")
    return value


def _public_url(settings: Any, path: str) -> str:
    base = str(getattr(settings, "billing_public_url", "") or "").rstrip("/")
    return f"{base}{path}" if base else path


def provider_options(settings: Any) -> dict[str, Any]:
    """The gateways this deployment can sell through, without any secret."""
    options = [
        {
            "code": gateway.code,
            "label": gateway.label,
            "description": gateway.description,
            "portal": gateway.portal,
            "trial": gateway.trial,
        }
        for gateway in gateways.gateway_options(settings)
    ]
    return {
        "enabled": bool(options),
        "default": gateways.resolve_provider(settings, None) if options else "",
        "trial_days": int(getattr(settings, "billing_trial_days", DEFAULT_TRIAL_DAYS) or 0),
        "providers": options,
    }


def start_checkout(
    db: Session,
    settings: Any,
    *,
    tenant_id: str,
    email: str,
    plan_code: str,
    provider: str | None = None,
    poster: Poster | None = None,
) -> dict[str, Any]:
    """Open a hosted checkout page for one paid plan."""
    code = (plan_code or "").strip().upper()
    spec = PLAN_CATALOG.get(code)
    if spec is None or (not spec.is_public and not code.endswith("_ANNUAL")):
        raise BillingError("That plan does not exist.")
    if spec.price_cents <= 0:
        raise BillingError("That plan has no price. Ask support for a quotation.")
    chosen = gateways.resolve_provider(settings, provider)
    if not chosen:
        raise BillingError("Billing is not open yet. Ask support to grant a plan.")
    reference = f"beacon-{tenant_id[:12]}-{uuid.uuid4().hex[:12]}"
    # A referral reward earned at 10 confirmed referrals discounts the next
    # paid plan checkout. The server computes the amount; the browser never
    # sends a price or a discount.
    reward = None
    try:
        from app.services.referrals import earned_reward, reward_discount_cents

        reward = earned_reward(db, tenant_id)
    except Exception:
        reward = None
    amount_cents = spec.price_cents
    if reward:
        amount_cents = reward_discount_cents(spec.price_cents, int(reward.get("percent") or 0))
    request = gateways.checkout_request(
        settings,
        chosen,
        tenant_id=tenant_id,
        email=email,
        plan_code=spec.code,
        plan_name=spec.name,
        amount_cents=amount_cents,
        currency=spec.currency,
        interval=spec.interval,
        success_url=_public_url(settings, "/ui/billing?checkout=done"),
        cancel_url=_public_url(settings, "/ui/billing?checkout=canceled"),
        reference=reference,
    )
    url = _send(request, settings, poster)
    # The provider is written on the subscription only when its webhook first
    # confirms a payment. A browser callback proves nothing.
    return {
        "provider": chosen,
        "url": url,
        "reference": reference,
        "plan_code": spec.code,
        "amount_cents": amount_cents,
        "discount_percent": int(reward.get("percent") or 0) if reward else 0,
    }


def tenant_credit_summary(db: Session, tenant_id: str) -> dict[str, Any]:
    """Return balances and recent transactions for one tenant."""
    set_database_tenant(db, tenant_id)
    balances = {bucket: 0 for bucket in CREDIT_BUCKETS}
    for row in db.scalars(select(CreditBucket).where(CreditBucket.tenant_id == tenant_id)).all():
        if row.bucket in balances:
            balances[row.bucket] = int(row.balance or 0)
    transactions = []
    for row in db.scalars(
        select(CreditTransaction)
        .where(CreditTransaction.tenant_id == tenant_id)
        .order_by(CreditTransaction.created_at.desc())
        .limit(20)
    ).all():
        transactions.append(
            {
                "id": row.id,
                "bucket": row.bucket,
                "amount": int(row.amount or 0),
                "reason": row.reason,
                "ref_id": row.ref_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return {"balances": balances, "transactions": transactions}


def start_topup_checkout(
    db: Session,
    settings: Any,
    *,
    tenant_id: str,
    email: str,
    bucket: str,
    pack_code: str,
    provider: str | None = None,
    poster: Poster | None = None,
) -> dict[str, Any]:
    """Open a hosted checkout page for one credit top-up pack."""
    bucket = (bucket or "").strip().lower()
    if bucket not in {"trading", "companion", "learning", "research"}:
        raise BillingError("Unknown credit bucket.")

    set_database_tenant(db, tenant_id)
    entitlement = db.get(TenantEntitlement, tenant_id)
    plan_code = str(getattr(entitlement, "plan_code", "") or "").upper()
    if plan_code == "PAPER":
        month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        existing_pack = db.scalar(
            select(CreditPack).where(
                CreditPack.tenant_id == tenant_id,
                CreditPack.created_at >= month_start,
            )
        )
        if existing_pack is not None:
            raise BillingError("The Paper plan allows one top-up pack per month.")
    code = (pack_code or "").strip().lower()
    pack = next((p for p in TOPUP_PACKS if p["code"] == code), None)
    if pack is None:
        raise BillingError("Unknown top-up pack.")
    chosen = gateways.resolve_provider(settings, provider)
    if not chosen:
        raise BillingError("Billing is not open yet. Ask support to grant credits.")
    reference = f"beacon-topup-{tenant_id[:12]}-{uuid.uuid4().hex[:12]}"
    credit_pack = CreditPack(
        tenant_id=tenant_id,
        pack_code=pack["code"],
        bucket=bucket,
        credits=int(pack["credits"]),
        price_cents=int(pack["price_cents"]),
        status="pending",
    )
    db.add(credit_pack)
    db.flush()
    request = gateways.checkout_request(
        settings,
        chosen,
        tenant_id=tenant_id,
        email=email,
        plan_code=f"TOPUP:{credit_pack.id}",
        plan_name=f"Credit top-up ({pack['code']})",
        amount_cents=int(pack["price_cents"]),
        currency="USD",
        interval="MONTH",
        success_url=_public_url(settings, "/ui/billing?checkout=done"),
        cancel_url=_public_url(settings, "/ui/billing?checkout=canceled"),
        reference=reference,
    )
    try:
        url = _send(request, settings, poster)
    except Exception:
        db.delete(credit_pack)
        db.commit()
        raise
    db.commit()
    return {"provider": chosen, "url": url, "reference": reference, "pack": pack["code"], "bucket": bucket}


def start_portal(
    db: Session,
    settings: Any,
    *,
    tenant_id: str,
    poster: Poster | None = None,
) -> dict[str, Any]:
    """Open the provider's own page for cards, invoices and cancellation."""
    subscription = db.get(Subscription, tenant_id)
    provider = (subscription.provider if subscription else "") or ""
    if provider in {"", "internal"}:
        raise BillingError("This account has no payment provider yet. Pay for a plan first.")
    customer_id = (subscription.provider_customer_id if subscription else "") or ""
    request = gateways.portal_request(
        settings,
        provider,
        customer_id=customer_id,
        return_url=_public_url(settings, "/ui/billing"),
    )
    if request is None:
        raise BillingError("This provider has no customer portal. Read your invoices here.")
    if not request.redirect_keys:
        return {"provider": provider, "url": request.url}
    return {"provider": provider, "url": _send(request, settings, poster)}


def _set_billing_lookup(
    db: Session,
    provider: str,
    customer_id: str | None,
    subscription_id: str | None,
) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text(
            "SELECT set_config('app.billing_provider', :provider, true), "
            "set_config('app.billing_customer_id', :customer, true), "
            "set_config('app.billing_subscription_id', :subscription, true)"
        ),
        {
            "provider": provider,
            "customer": customer_id or "",
            "subscription": subscription_id or "",
        },
    )


def _clear_billing_lookup(db: Session) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text(
            "SELECT set_config('app.billing_provider', '', true), "
            "set_config('app.billing_customer_id', '', true), "
            "set_config('app.billing_subscription_id', '', true)"
        )
    )


def _set_unmatched_inbox(db: Session, enabled: bool) -> None:
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text("SELECT set_config('app.billing_inbox', :value, true)"),
        {"value": "unmatched" if enabled else ""},
    )


def _tenant_for_customer(db: Session, provider: str, customer_id: str | None) -> str | None:
    if not customer_id:
        return None
    return db.scalar(
        select(Subscription.tenant_id).where(
            Subscription.provider == provider,
            Subscription.provider_customer_id == customer_id,
        )
    )


def _tenant_for_subscription(db: Session, provider: str, subscription_id: str | None) -> str | None:
    if not subscription_id:
        return None
    return db.scalar(
        select(Subscription.tenant_id).where(
            Subscription.provider == provider,
            Subscription.provider_subscription_id == subscription_id,
        )
    )


def _tenant_for_billing_event(db: Session, provider: str, event: gateways.BillingEvent) -> str | None:
    """Find the tenant for an event that has no tenant metadata."""
    _set_billing_lookup(db, provider, event.customer_id, event.subscription_id)
    try:
        tenant_id = _tenant_for_customer(db, provider, event.customer_id)
        if tenant_id is None:
            tenant_id = _tenant_for_subscription(db, provider, event.subscription_id)
        return tenant_id
    finally:
        _clear_billing_lookup(db)


def _set_entitlement_status(db: Session, tenant_id: str, status: str) -> None:
    entitlement = db.get(TenantEntitlement, tenant_id)
    if entitlement is not None:
        entitlement.status = status
        db.add(entitlement)
    if str(status or "").upper() != "ACTIVE":
        from app.services.strategy_configs import deactivate_user_live_configs_for_tenant

        deactivate_user_live_configs_for_tenant(db, tenant_id, reason="plan_inactive")


def _record_invoice(db: Session, tenant_id: str, event: gateways.BillingEvent, now: datetime) -> None:
    if not event.invoice_id:
        return
    row = db.get(Invoice, {"provider": event.provider, "provider_invoice_id": event.invoice_id})
    if row is None:
        row = Invoice(
            provider=event.provider,
            provider_invoice_id=event.invoice_id,
            tenant_id=tenant_id,
            created_at=now,
        )
        db.add(row)
    row.tenant_id = tenant_id
    row.amount_cents = int(event.amount_cents or 0)
    row.currency = (event.currency or "USD").upper()[:3]
    row.status = "PAID" if event.kind == gateways.PAID else "OPEN"
    row.period_end = event.period_end
    row.hosted_url = event.hosted_url
    row.pdf_url = event.pdf_url


def _downgrade(db: Session, tenant_id: str, *, status: str = "ACTIVE", source: str = "PLAN") -> None:
    apply_plan(db, tenant_id, DEFAULT_PLAN_CODE, status=status, source=source)
    subscription = db.get(Subscription, tenant_id)
    if subscription is not None:
        subscription.cancel_at_period_end = False
        subscription.ended_at = _now()
        db.add(subscription)


def _apply(db: Session, event: gateways.BillingEvent, tenant_id: str, now: datetime) -> None:
    subscription = db.get(Subscription, tenant_id)
    if subscription is None:
        subscription = Subscription(tenant_id=tenant_id, plan_code=DEFAULT_PLAN_CODE, seats=1)
        db.add(subscription)
        db.flush()

    if event.kind == gateways.FAILED:
        # Grace: the snapshot stays ACTIVE until the dunning job acts.
        subscription.status = "PAST_DUE"
        db.add(subscription)
        notify(
            db,
            tenant_id,
            "Payment failed",
            "Your last payment did not go through. Your plan stays in grace for now. Fix the card on the billing page.",
            "BILLING",
        )
        return

    raw_plan_code = (event.plan_code or subscription.plan_code or DEFAULT_PLAN_CODE)
    plan_code = raw_plan_code.upper()
    topup_pack_id = None
    if plan_code.startswith("TOPUP:"):
        topup_pack_id = raw_plan_code.split(":", 1)[1].strip()
        plan_code = "TOPUP"

    if plan_code == "TOPUP" and event.kind in {gateways.PAID, gateways.UPDATED}:
        if topup_pack_id:
            pack = db.get(CreditPack, int(topup_pack_id))
            if pack is not None and pack.tenant_id != tenant_id:
                pack = None
        else:
            pack = db.scalar(
                select(CreditPack).where(
                    CreditPack.tenant_id == tenant_id,
                    CreditPack.status == "pending",
                ).order_by(CreditPack.created_at.desc())
            )
        if pack is not None:
            grant_topup(db, tenant_id, pack.bucket, pack.credits, pack_id=str(pack.id))
            pack.status = "granted"
            pack.purchased_at = now
            db.add(pack)
            db.commit()
            notify(db, tenant_id, "Credits added", f"{pack.credits} credits added to your {pack.bucket} bucket.", "BILLING")
        return

    entitlement_status = _PROVIDER_STATUS.get((event.status or "").upper(), "ACTIVE")

    if event.kind == gateways.CANCELED:
        subscription.cancel_at_period_end = True
        subscription.status = "CANCELED"
        if event.period_end:
            subscription.current_period_end = event.period_end
        db.add(subscription)
        # Cancellation turns user live strategies off at once, even when the
        # paid period still runs to its end date. Fail closed.
        from app.services.strategy_configs import deactivate_user_live_configs_for_tenant

        deactivate_user_live_configs_for_tenant(db, tenant_id, reason="subscription_canceled")
        if not event.period_end or event.period_end <= now:
            _downgrade(db, tenant_id)
        # Automatic refund-window rejection: a canceled paid plan rejects any
        # pending referral for this tenant before it can be confirmed.
        try:
            from app.services.referrals import reject_referral

            reject_referral(db, tenant_id, "subscription canceled")
        except Exception:
            pass
        return

    if event.kind not in {gateways.PAID, gateways.UPDATED}:
        return

    if event.kind == gateways.PAID:
        entitlement_status = "ACTIVE"
    apply_plan(db, tenant_id, plan_code, status=entitlement_status, source="PROVIDER")
    subscription = db.get(Subscription, tenant_id)
    if subscription is None:
        return
    subscription.provider = event.provider
    subscription.status = "ACTIVE" if event.kind == gateways.PAID else (event.status or "ACTIVE")
    if event.customer_id:
        subscription.provider_customer_id = event.customer_id
    if event.subscription_id:
        subscription.provider_subscription_id = event.subscription_id
    if event.period_end:
        subscription.current_period_end = event.period_end
    if event.cancel_at_period_end is not None:
        subscription.cancel_at_period_end = event.cancel_at_period_end
    if event.kind == gateways.PAID:
        subscription.trial_ends_at = None
    db.add(subscription)
    _record_invoice(db, tenant_id, event, now)
    if event.kind == gateways.PAID:
        notify(
            db,
            tenant_id,
            "Payment received",
            f"You are on the {PLAN_NAMES.get(plan_code, plan_code)} plan. Thank you.",
            "BILLING",
        )
        # Confirm any pending referral for this tenant and grant the bonus
        # credits once. Save the paid plan first so a referral failure cannot
        # undo it.
        db.commit()
        try:
            from app.services.referrals import confirm_paid_referral

            confirm_paid_referral(
                db,
                tenant_id,
                invoice_id=event.invoice_id or event.event_id,
            )
        except Exception:
            pass
        # A paid plan invoice uses the tenant's earned referral reward once.
        try:
            from app.services.referrals import mark_reward_applied

            set_database_tenant(db, tenant_id)
            mark_reward_applied(db, tenant_id, event.invoice_id or event.event_id)
        except Exception:
            pass


def record_webhook(
    db: Session,
    settings: Any,
    provider: str,
    headers: Mapping[str, str],
    raw: bytes,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify, store once, then apply one provider event."""
    code = (provider or "").strip().lower()
    if code not in gateways.GATEWAY_CODES:
        raise BillingError("Unknown payment provider.")
    if not gateways.is_enabled(settings, code):
        raise BillingError("This payment provider is not open.")
    if not gateways.verify_webhook(settings, code, headers, raw):
        raise PermissionError("Webhook signature mismatch.")
    try:
        payload = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise BillingError("The event body is not JSON.") from exc
    if not isinstance(payload, dict):
        raise BillingError("The event body is not a JSON object.")
    event = gateways.parse_event(code, payload)
    if event is None:
        raise BillingError("The event has no identifier.")

    stamp = now or _now()

    # Resolve the tenant before touching any tenant-scoped table. Provider
    # events with metadata carry the tenant; renewals and failures need a
    # narrow lookup by the stored customer or subscription id.
    tenant_id: str | None = None
    if event.kind != gateways.IGNORED:
        tenant_id = event.tenant_id
        if tenant_id:
            if db.get(Tenant, tenant_id) is None:
                tenant_id = None
        else:
            set_database_tenant(db, "")
            tenant_id = _tenant_for_billing_event(db, code, event)

    if tenant_id:
        set_database_tenant(db, tenant_id)
    else:
        # The inbox allows NULL-tenant rows only inside this transaction scope.
        set_database_tenant(db, "")

    # Look at NULL-tenant rows too, so a later retry can adopt an earlier
    # unmatched event once the tenant is known.
    _set_unmatched_inbox(db, True)
    row = db.scalar(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider == code,
            BillingWebhookEvent.provider_event_id == event.event_id,
        )
    )
    if tenant_id and row is not None and row.tenant_id is None:
        row.tenant_id = tenant_id
        db.add(row)
        db.flush()
    if tenant_id:
        _set_unmatched_inbox(db, False)
    # A settled event changes nothing the second time. A failed one, or one a
    # crash left half-written, is applied again: the provider retries it and
    # the state machine is idempotent, so a retry can only help.
    if row is not None and row.status in {"APPLIED", "IGNORED"}:
        return {"status": "duplicate", "provider": code, "event_id": event.event_id}
    if row is None:
        row = BillingWebhookEvent(
            provider=code,
            provider_event_id=event.event_id,
            kind=event.kind,
            status="RECEIVED",
            tenant_id=tenant_id,
            payload_json=json.dumps(payload)[:20000],
            received_at=stamp,
        )
        db.add(row)
        try:
            db.flush()
        except Exception:
            # Another request inserted the same event first.
            db.rollback()
            return {"status": "duplicate", "provider": code, "event_id": event.event_id}
    else:
        row.tenant_id = tenant_id
        row.kind = event.kind
        row.status = "RECEIVED"
        row.error = None
        row.processed_at = None
        row.payload_json = json.dumps(payload)[:20000]
        db.add(row)

    if event.kind == gateways.IGNORED:
        row.status = "IGNORED"
        row.processed_at = stamp
        db.commit()
        return {"status": "ignored", "provider": code, "event_id": event.event_id}

    if not tenant_id:
        row.status = "FAILED"
        row.error = "No tenant matches this event."
        row.processed_at = stamp
        db.commit()
        return {"status": "unmatched", "provider": code, "event_id": event.event_id}

    try:
        _apply(db, event, tenant_id, stamp)
        row.status = "APPLIED"
        row.processed_at = stamp
        db.commit()
    except Exception as exc:  # noqa: BLE001 - one bad event must not poison the inbox
        db.rollback()
        failed = db.scalar(
            select(BillingWebhookEvent).where(
                BillingWebhookEvent.provider == code,
                BillingWebhookEvent.provider_event_id == event.event_id,
            )
        )
        if failed is None:
            failed = BillingWebhookEvent(
                provider=code,
                provider_event_id=event.event_id,
                kind=event.kind,
                tenant_id=tenant_id,
                payload_json=json.dumps(payload)[:20000],
                received_at=stamp,
            )
            db.add(failed)
        failed.tenant_id = tenant_id
        failed.status = "FAILED"
        failed.error = str(exc)[:255]
        failed.processed_at = stamp
        db.commit()
        return {
            "status": "failed",
            "provider": code,
            "event_id": event.event_id,
            "tenant_id": tenant_id,
            "kind": event.kind,
            "retryable": True,
        }
    return {
        "status": "applied",
        "provider": code,
        "event_id": event.event_id,
        "tenant_id": tenant_id,
        "kind": event.kind,
    }


def trial_available(db: Session, tenant_id: str) -> bool:
    """True when the paid-plan trial can start on this account.

    A trial starts only from the active Paper plan. The Paper signal trial also
    sets ``trial_used`` and a ``trial_ends_at`` date, so that signal-only state
    must not block the paid-plan trial. A paid trial that ended or a paid plan
    that was later cancelled does not qualify again.
    """
    entitlement = db.get(TenantEntitlement, tenant_id)
    if entitlement is not None:
        if str(entitlement.plan_code or "").upper() != DEFAULT_PLAN_CODE:
            return False
        if str(entitlement.status or "").upper() != "ACTIVE":
            return False
        if str(entitlement.source or "").upper() != "PLAN":
            return False
    subscription = db.get(Subscription, tenant_id)
    if subscription is None or not subscription.trial_used:
        return True
    # The signal trial always writes trial_ends_at. A paid subscription clears
    # it, so a former paying account has no date here and cannot retry.
    return subscription.status == "ACTIVE" and subscription.trial_ends_at is not None


def start_trial(db: Session, settings: Any, *, tenant_id: str, plan_code: str) -> dict[str, Any]:
    """Give one paid plan a free trial, once per tenant, with no card."""
    days = int(getattr(settings, "billing_trial_days", DEFAULT_TRIAL_DAYS) or 0)
    if days <= 0:
        raise BillingError("Trials are closed.")
    code = (plan_code or "").strip().upper()
    spec = PLAN_CATALOG.get(code)
    if spec is None or spec.price_cents <= 0:
        raise BillingError("That plan has no trial.")
    if not trial_available(db, tenant_id):
        raise BillingError("This account cannot start a trial.")
    subscription = db.get(Subscription, tenant_id)
    if subscription is None:
        subscription = Subscription(tenant_id=tenant_id, plan_code=DEFAULT_PLAN_CODE, seats=1)
        db.add(subscription)
    ends = _now() + timedelta(days=days)
    apply_plan(db, tenant_id, spec.code, status="ACTIVE", source="TRIAL")
    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    subscription.trial_used = True
    subscription.trial_ends_at = ends
    subscription.status = "TRIALING"
    db.add(subscription)
    db.commit()
    return {
        "plan_code": spec.code,
        "status": "TRIALING",
        "trial_ends_at": ends.isoformat(),
        "trial_days": days,
    }


def run_maintenance(db: Session, settings: Any, *, now: datetime | None = None) -> dict[str, int]:
    """End finished trials, apply dunning, and close cancelled periods.

    Called by a scheduled job. Safe to run twice: every step checks state.

    ``subscriptions`` and ``tenant_entitlements`` are tenant-scoped under
    PostgreSQL row-level security, so a platform-wide scan under one tenant
    scope sees no rows. The tenant list comes from ``tenants``, which is not
    row-level-security scoped, and each tenant runs under its own scope, the
    same per-tenant pattern as ``platform_aggregates``.

    The tenant switch is the same job as row-level security. A cached
    subscription from the last tenant must not be written under the next
    one. So each tenant is read fresh under its own scope, its rows are
    expired before the flush, and it is cleared from the session after.
    """
    stamp = now or _now()
    grace = int(getattr(settings, "billing_dunning_grace_days", DEFAULT_DUNNING_GRACE_DAYS) or 0)
    trials = dunning = closed = 0
    tenant_ids = list(db.scalars(select(Tenant.id)).all())
    for tenant_id in tenant_ids:
        set_database_tenant(db, tenant_id)
        db.expire_all()
        subscription = db.get(Subscription, tenant_id)
        if subscription is None:
            continue
        trial_end = _aware(subscription.trial_ends_at)
        period_end = _aware(subscription.current_period_end)
        if subscription.status == "TRIALING" and trial_end and trial_end <= stamp:
            _downgrade(db, tenant_id, status="READ_ONLY", source="TRIAL")
            subscription = db.get(Subscription, tenant_id)
            if subscription is not None:
                subscription.status = "TRIAL_ENDED"
                db.add(subscription)
            notify(
                db,
                tenant_id,
                "Trial ended",
                "Your free trial ended. You are on the Paper plan now, read-only. Choose a plan on the billing page to write again.",
                "BILLING",
            )
            db.flush()
            trials += 1
        elif subscription.status == "PAST_DUE" and grace >= 0:
            changed = _aware(subscription.updated_at) or stamp
            if (stamp - changed) >= timedelta(days=grace):
                _set_entitlement_status(db, tenant_id, "READ_ONLY")
                notify(
                    db,
                    tenant_id,
                    "Plan is read-only",
                    "The grace days passed with no payment. Reads and exits stay open. Fix the card on the billing page to write again.",
                    "BILLING",
                )
                db.flush()
                dunning += 1
        elif subscription.cancel_at_period_end and period_end and period_end <= stamp:
            _downgrade(db, tenant_id)
            notify(
                db,
                tenant_id,
                "Plan ended",
                "Your paid period ended. You are on the Paper plan now. Choose a plan on the billing page to upgrade again.",
                "BILLING",
            )
            db.flush()
            closed += 1
        db.expunge_all()
    set_database_tenant(db, "")
    db.info.pop("tenant_id", None)
    db.commit()
    return {"trials_ended": trials, "dunning_read_only": dunning, "periods_closed": closed}


def tenant_invoices(db: Session, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Invoice)
        .where(Invoice.tenant_id == tenant_id)
        .order_by(Invoice.created_at.desc())
        .limit(max(1, min(limit, 200)))
    ).all()
    return [
        {
            "provider": row.provider,
            "invoice_id": row.provider_invoice_id,
            "amount_cents": row.amount_cents,
            "currency": row.currency,
            "status": row.status,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "hosted_url": row.hosted_url,
            "pdf_url": row.pdf_url,
        }
        for row in rows
    ]


def billing_context(db: Session, tenant_id: str) -> dict[str, Any]:
    """Everything the billing page and the plan gate read."""
    from datetime import UTC, datetime

    from app.models import CreditPack
    from app.services.referrals import create_referral_code, referral_progress, referral_terms

    plan_payload = tenant_plan_payload(db, tenant_id)
    plan_code = str((plan_payload.get("plan") or {}).get("code") or "").upper()

    topup_allowed = True
    topup_cap_reason = ""
    if plan_code == "PAPER":
        month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        existing_pack = db.scalar(
            select(CreditPack).where(
                CreditPack.tenant_id == tenant_id,
                CreditPack.created_at >= month_start,
            )
        )
        if existing_pack is not None:
            topup_allowed = False
            topup_cap_reason = "The Paper plan allows one top-up pack per month."

    return {
        "plan": plan_payload,
        "plans": public_plan_payload(),
        "invoices": tenant_invoices(db, tenant_id),
        "referral_code": create_referral_code(db, tenant_id),
        "referral_progress": referral_progress(db, tenant_id),
        "referral_terms": referral_terms(),
        "topup_allowed": topup_allowed,
        "topup_cap_reason": topup_cap_reason,
        "credit_allowances": base_credits_by_bucket(plan_code),
        "trial_available": trial_available(db, tenant_id),
    }
