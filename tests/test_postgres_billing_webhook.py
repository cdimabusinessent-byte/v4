"""PostgreSQL RLS tests for the billing webhook and referral flow."""

from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import (
    AppUser,
    BillingWebhookEvent,
    CreditBucket,
    CreditPack,
    Invoice,
    ReferralAttribution,
    ReferralCode,
    Subscription,
    Tenant,
    TenantEntitlement,
)
from app.schemas import MobileAuthRegisterRequest
from app.services import billing
from app.services.auth import MobileAuthService
from app.services.credits import balances
from app.services.referrals import (
    attribute_referral,
    confirm_paid_referral,
    create_referral_code,
    referral_summary,
)
from app.services.tenancy import TenantScope, set_database_tenant

PASSWORD = "correct-horse-battery-staple"


def _create_tenant(db: Session, name: str) -> Tenant:
    tenant = Tenant(id=str(uuid4()), name=name, kind="PERSONAL", status="ACTIVE")
    db.add(tenant)
    db.commit()
    return tenant


def _clear_tenant(db: Session) -> None:
    db.info.pop("tenant_id", None)
    db.commit()


def _register(db: Session, email: str, referral_code: str | None = None) -> tuple[dict, AppUser]:
    result = MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
            referral_code=referral_code,
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return result, user


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        billing_enabled=True,
        billing_provider="custom",
        billing_public_url="https://beacon.test",
        billing_trial_days=14,
        billing_dunning_grace_days=7,
        request_timeout_seconds=5.0,
        stripe_secret_key="",
        stripe_webhook_secret="",
        stripe_portal_return_url="",
        paystack_secret_key="",
        paystack_webhook_secret="",
        paystack_base_url="https://api.paystack.co",
        coinbase_commerce_api_key="",
        coinbase_commerce_webhook_secret="",
        coinbase_commerce_base_url="https://api.commerce.coinbase.com",
        custom_gateway_name="Custom gateway",
        custom_gateway_checkout_url="https://pay.example/checkout",
        custom_gateway_portal_url="",
        custom_gateway_api_key="custom_key",
        custom_gateway_webhook_secret="whsec_custom",
        custom_gateway_webhook_header="X-Beacon-Signature",
        custom_gateway_redirect_key="url",
    )


def _deliver(db: Session, payload: dict) -> dict:
    raw = json.dumps(payload).encode()
    signature = hmac.new(b"whsec_custom", raw, hashlib.sha256).hexdigest()
    return billing.record_webhook(
        db,
        _settings(),
        "custom",
        {"X-Beacon-Signature": signature},
        raw,
    )


def _paid_payload(tenant_id: str, *, event_id: str, customer_id: str, invoice_id: str) -> dict:
    return {
        "id": event_id,
        "event": "payment.paid",
        "tenant_id": tenant_id,
        "plan_code": "TRADER",
        "customer_id": customer_id,
        "subscription_id": "sub-A",
        "invoice_id": invoice_id,
        "amount_cents": 4900,
        "currency": "USD",
    }


@pytest.mark.postgres
def test_billing_webhook_is_tenant_scoped_and_customer_lookup_works(postgres_db):
    """A webhook with no session sets its tenant before writes and finds renewals."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")
    _clear_tenant(postgres_db)

    paid = _paid_payload(tenant_a.id, event_id="evt-paid-1", customer_id="cus-A", invoice_id="inv-A")
    result = _deliver(postgres_db, paid)
    assert result["status"] == "applied", result
    assert result["tenant_id"] == tenant_a.id

    set_database_tenant(postgres_db, tenant_a.id)
    subscription = postgres_db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_a.id))
    assert subscription is not None
    assert subscription.provider == "custom"
    assert subscription.provider_customer_id == "cus-A"
    assert subscription.provider_subscription_id == "sub-A"
    assert subscription.status == "ACTIVE"
    entitlement = postgres_db.get(TenantEntitlement, tenant_a.id)
    assert entitlement is not None and entitlement.plan_code == "TRADER"
    invoice = postgres_db.scalar(select(Invoice).where(Invoice.provider_invoice_id == "inv-A"))
    assert invoice is not None and invoice.tenant_id == tenant_a.id
    inbox = postgres_db.scalar(
        select(BillingWebhookEvent).where(BillingWebhookEvent.provider_event_id == "evt-paid-1")
    )
    assert inbox is not None and inbox.status == "APPLIED" and inbox.tenant_id == tenant_a.id

    # Another tenant cannot read the event, invoice, or subscription.
    set_database_tenant(postgres_db, tenant_b.id)
    assert postgres_db.scalars(select(BillingWebhookEvent)).all() == []
    assert postgres_db.scalars(select(Invoice)).all() == []
    assert postgres_db.scalars(select(Subscription)).all() == []

    # A failed renewal has no tenant metadata. Customer id lookup finds the tenant.
    _clear_tenant(postgres_db)
    failed = _deliver(
        postgres_db,
        {
            "id": "evt-failed-1",
            "event": "payment.failed",
            "customer_id": "cus-A",
            "subscription_id": "sub-A",
        },
    )
    assert failed["status"] == "applied", failed
    assert failed["tenant_id"] == tenant_a.id
    set_database_tenant(postgres_db, tenant_a.id)
    subscription = postgres_db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_a.id))
    assert subscription is not None and subscription.status == "PAST_DUE"

    # Subscription id lookup also works when an update has no customer field.
    _clear_tenant(postgres_db)
    updated = _deliver(
        postgres_db,
        {
            "id": "evt-updated-1",
            "event": "subscription.updated",
            "subscription_id": "sub-A",
            "plan_code": "TRADER",
            "status": "active",
        },
    )
    assert updated["status"] == "applied", updated
    assert updated["tenant_id"] == tenant_a.id

    # Replaying the settled event is a duplicate and changes nothing.
    _clear_tenant(postgres_db)
    replay = _deliver(postgres_db, paid)
    assert replay["status"] == "duplicate", replay

    # An unknown event is stored once in the unmatched inbox, with no tenant.
    _clear_tenant(postgres_db)
    unmatched = _deliver(
        postgres_db,
        {
            "id": "evt-unknown-1",
            "event": "payment.paid",
            "customer_id": "cus-unknown",
            "plan_code": "TRADER",
        },
    )
    assert unmatched["status"] == "unmatched", unmatched

    # An ignored event is also stored with no tenant.
    _clear_tenant(postgres_db)
    ignored = _deliver(postgres_db, {"id": "evt-ignored-1", "event": "something.else"})
    assert ignored["status"] == "ignored", ignored

    postgres_db.execute(
        text("SELECT set_config('app.billing_inbox', :value, true)"),
        {"value": "unmatched"},
    )
    rows = {
        row.provider_event_id: row
        for row in postgres_db.scalars(select(BillingWebhookEvent)).all()
    }
    assert rows["evt-unknown-1"].status == "FAILED"
    assert rows["evt-unknown-1"].tenant_id is None
    assert rows["evt-ignored-1"].status == "IGNORED"
    assert rows["evt-ignored-1"].tenant_id is None
    postgres_db.rollback()


@pytest.mark.postgres
def test_unmatched_event_is_adopted_when_the_tenant_later_matches(postgres_db):
    """A retry can adopt an earlier NULL-tenant event once a customer maps to a tenant."""
    tenant = _create_tenant(postgres_db, "Tenant A")
    payload = {
        "id": "evt-late-1",
        "event": "payment.paid",
        "plan_code": "TRADER",
        "customer_id": "cus-late",
        "subscription_id": "sub-late",
        "invoice_id": "inv-late",
    }
    _clear_tenant(postgres_db)
    first = _deliver(postgres_db, payload)
    assert first["status"] == "unmatched", first

    postgres_db.execute(
        text("SELECT set_config('app.billing_inbox', :value, true)"),
        {"value": "unmatched"},
    )
    row = postgres_db.scalar(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt-late-1"
        )
    )
    assert row is not None
    assert row.status == "FAILED"
    assert row.tenant_id is None
    postgres_db.rollback()

    # The subscription now carries the provider customer id from the event.
    set_database_tenant(postgres_db, tenant.id)
    postgres_db.add(
        Subscription(
            tenant_id=tenant.id,
            plan_code="PAPER",
            status="ACTIVE",
            provider="custom",
            provider_customer_id="cus-late",
            provider_subscription_id="sub-late",
            seats=1,
        )
    )
    postgres_db.commit()

    _clear_tenant(postgres_db)
    second = _deliver(postgres_db, payload)
    assert second["status"] == "applied", second
    assert second["tenant_id"] == tenant.id

    set_database_tenant(postgres_db, tenant.id)
    rows = postgres_db.scalars(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt-late-1"
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].tenant_id == tenant.id
    assert rows[0].status == "APPLIED"
    assert postgres_db.get(TenantEntitlement, tenant.id).plan_code == "TRADER"

    # No NULL-tenant copy is left behind.
    postgres_db.execute(
        text("SELECT set_config('app.billing_inbox', :value, true)"),
        {"value": "unmatched"},
    )
    assert postgres_db.scalars(
        select(BillingWebhookEvent).where(BillingWebhookEvent.tenant_id.is_(None))
    ).all() == []
    postgres_db.rollback()


@pytest.mark.postgres
def test_topup_webhook_is_tenant_scoped(postgres_db):
    """A top-up event grants credits only in its tenant scope."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")

    set_database_tenant(postgres_db, tenant_a.id)
    pack = CreditPack(
        tenant_id=tenant_a.id,
        pack_code="small",
        bucket="trading",
        credits=250,
        price_cents=500,
        status="pending",
    )
    postgres_db.add(pack)
    postgres_db.commit()
    pack_id = pack.id

    _clear_tenant(postgres_db)
    result = _deliver(
        postgres_db,
        {
            "id": "evt-topup-1",
            "event": "payment.paid",
            "tenant_id": tenant_a.id,
            "plan_code": f"TOPUP:{pack_id}",
        },
    )
    assert result["status"] == "applied", result
    assert result["tenant_id"] == tenant_a.id

    set_database_tenant(postgres_db, tenant_a.id)
    granted_pack = postgres_db.scalar(select(CreditPack).where(CreditPack.id == pack_id))
    assert granted_pack is not None and granted_pack.status == "granted"
    bucket = postgres_db.scalar(
        select(CreditBucket).where(
            CreditBucket.tenant_id == tenant_a.id,
            CreditBucket.bucket == "trading",
        )
    )
    assert bucket is not None and bucket.balance == 250

    set_database_tenant(postgres_db, tenant_b.id)
    assert postgres_db.scalars(select(CreditPack)).all() == []
    assert postgres_db.scalars(select(CreditBucket)).all() == []


@pytest.mark.postgres
def test_failed_webhook_is_retried_under_rls(postgres_db, monkeypatch):
    """A failed event is stored under its tenant and can apply on retry."""
    tenant = _create_tenant(postgres_db, "Tenant A")
    payload = _paid_payload(tenant.id, event_id="evt-retry-1", customer_id="cus-retry", invoice_id="inv-retry")
    real_apply = billing._apply

    def broken_apply(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(billing, "_apply", broken_apply)
    _clear_tenant(postgres_db)
    first = _deliver(postgres_db, payload)
    assert first["status"] == "failed", first
    assert first["retryable"] is True

    set_database_tenant(postgres_db, tenant.id)
    row = postgres_db.scalar(
        select(BillingWebhookEvent).where(BillingWebhookEvent.provider_event_id == "evt-retry-1")
    )
    assert row is not None and row.status == "FAILED" and row.tenant_id == tenant.id
    assert postgres_db.get(TenantEntitlement, tenant.id).plan_code == "PAPER"

    monkeypatch.setattr(billing, "_apply", real_apply)
    _clear_tenant(postgres_db)
    second = _deliver(postgres_db, payload)
    assert second["status"] == "applied", second

    set_database_tenant(postgres_db, tenant.id)
    rows = postgres_db.scalars(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider == "custom",
            BillingWebhookEvent.provider_event_id == "evt-retry-1",
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].status == "APPLIED"
    assert postgres_db.get(TenantEntitlement, tenant.id).plan_code == "TRADER"


@pytest.mark.postgres
def test_referral_signup_through_mobile_auth_service_under_rls(postgres_db):
    """Registering with a referral code works end to end under RLS."""
    _clear_tenant(postgres_db)
    referrer_result, referrer = _register(postgres_db, "referrer@example.com")
    assert referrer_result["user"]["tenant_id"] == referrer.tenant_id

    code = create_referral_code(postgres_db, referrer.tenant_id, referrer.id)
    assert code

    # Sign up the invited account with no tenant set, through the API service.
    _clear_tenant(postgres_db)
    referred_result, referred = _register(
        postgres_db,
        "referred@example.com",
        referral_code=code,
    )
    assert referred_result["user"]["tenant_id"] == referred.tenant_id
    assert referred.tenant_id != referrer.tenant_id
    assert referred_result["session"]["token"]

    # The signup created the pending attribution under the new tenant.
    attribution = postgres_db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred.tenant_id
        )
    )
    assert attribution is not None
    assert attribution.referrer_tenant_id == referrer.tenant_id
    assert attribution.referred_tenant_id == referred.tenant_id
    assert attribution.referred_user_id == referred.id
    assert attribution.status == "pending"

    # The new account is provisioned on Paper, and the code stays hidden from it.
    set_database_tenant(postgres_db, referred.tenant_id)
    entitlement = postgres_db.get(TenantEntitlement, referred.tenant_id)
    assert entitlement is not None and entitlement.plan_code == "PAPER"
    assert postgres_db.scalars(select(ReferralCode)).all() == []

    # The referrer sees one pending signup through the normal summary call.
    assert referral_summary(postgres_db, referrer.tenant_id) == {
        "total": 1,
        "pending": 1,
        "confirmed": 0,
        "rejected": 0,
    }

    # A third tenant cannot see the attribution.
    stranger = _create_tenant(postgres_db, "Stranger")
    set_database_tenant(postgres_db, stranger.id)
    assert postgres_db.scalars(select(ReferralAttribution)).all() == []


@pytest.mark.postgres
def test_referral_flow_under_rls(postgres_db):
    """Signup attribution, paid webhook confirmation, and the bonus work once."""
    referrer = _create_tenant(postgres_db, "Referrer")
    referred = _create_tenant(postgres_db, "Referred")

    code = create_referral_code(postgres_db, referrer.id)
    assert attribute_referral(
        postgres_db,
        code=code,
        referred_tenant_id=referrer.id,
    ) is None  # no self-referral

    attribution = attribute_referral(
        postgres_db,
        code=code,
        referred_tenant_id=referred.id,
        referred_email="referred@example.com",
    )
    assert attribution is not None
    assert attribution.referrer_tenant_id == referrer.id
    assert attribution.referred_tenant_id == referred.id
    assert attribution.status == "pending"
    assert referral_summary(postgres_db, referrer.id) == {
        "total": 1,
        "pending": 1,
        "confirmed": 0,
        "rejected": 0,
    }
    before = balances(
        postgres_db,
        TenantScope(tenant_id=referrer.id, actor_user_id=1, role="OWNER"),
    )

    _clear_tenant(postgres_db)
    payload = _paid_payload(
        referred.id,
        event_id="evt-ref-paid-1",
        customer_id="cus-ref",
        invoice_id="inv-ref",
    )
    result = _deliver(postgres_db, payload)
    assert result["status"] == "applied", result
    assert result["tenant_id"] == referred.id

    set_database_tenant(postgres_db, referred.id)
    attribution = postgres_db.scalar(
        select(ReferralAttribution).where(ReferralAttribution.referred_tenant_id == referred.id)
    )
    assert attribution is not None
    assert attribution.status == "confirmed"
    assert attribution.first_invoice_id == "inv-ref"
    assert postgres_db.get(TenantEntitlement, referred.id).plan_code == "TRADER"

    set_database_tenant(postgres_db, referrer.id)
    assert referral_summary(postgres_db, referrer.id) == {
        "total": 1,
        "pending": 0,
        "confirmed": 1,
        "rejected": 0,
    }
    after = balances(
        postgres_db,
        TenantScope(tenant_id=referrer.id, actor_user_id=1, role="OWNER"),
    )
    assert after == {
        "trading": before["trading"] + 40,
        "companion": before["companion"] + 30,
        "learning": before["learning"] + 20,
        "research": before["research"] + 10,
    }

    # A paid replay and a direct confirmation call do not grant a second bonus.
    _clear_tenant(postgres_db)
    replay = _deliver(postgres_db, payload)
    assert replay["status"] == "duplicate", replay
    assert confirm_paid_referral(postgres_db, referred.id, invoice_id="inv-ref") == 0
    assert balances(
        postgres_db,
        TenantScope(tenant_id=referrer.id, actor_user_id=1, role="OWNER"),
    ) == after
