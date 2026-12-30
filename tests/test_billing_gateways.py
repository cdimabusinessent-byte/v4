"""M4: checkout, webhook inbox, trial, invoices, and the gateway adapters."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as app_main
from app.main import _background_billing_maintenance_loop, billing_maintenance_enabled, create_app, get_db, run_billing_maintenance_once
from app.models import (
    AppUser,
    Base,
    BillingWebhookEvent,
    Invoice,
    Plan,
    Subscription,
    TenantEntitlement,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services import billing, billing_gateways as gateways
from app.services.auth import MobileAuthService
from app.services.plans import has_feature

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def settings(**overrides) -> SimpleNamespace:
    values = {
        "billing_enabled": True,
        "billing_provider": "stripe",
        "billing_public_url": "https://beacon.test",
        "billing_trial_days": 14,
        "billing_dunning_grace_days": 7,
        "request_timeout_seconds": 5.0,
        "stripe_secret_key": "sk_test_value",
        "stripe_webhook_secret": "whsec_stripe",
        "stripe_portal_return_url": "",
        "paystack_secret_key": "sk_paystack",
        "paystack_webhook_secret": "whsec_paystack",
        "paystack_base_url": "https://api.paystack.co",
        "coinbase_commerce_api_key": "cc_key",
        "coinbase_commerce_webhook_secret": "whsec_coinbase",
        "coinbase_commerce_base_url": "https://api.commerce.coinbase.com",
        "custom_gateway_name": "Custom gateway",
        "custom_gateway_checkout_url": "https://pay.example/checkout",
        "custom_gateway_portal_url": "",
        "custom_gateway_api_key": "custom_key",
        "custom_gateway_webhook_secret": "whsec_custom",
        "custom_gateway_webhook_header": "X-Beacon-Signature",
        "custom_gateway_redirect_key": "url",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def signed_client(db: Session, email: str) -> tuple[TestClient, dict[str, str], str]:
    tenant_id = register(db, email)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return client, {"Authorization": f"Bearer {login['session']['token']}"}, tenant_id


def stripe_signature(secret: str, raw: bytes) -> dict[str, str]:
    stamp = "1734000000"
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return {"Stripe-Signature": f"t={stamp},v1={digest}"}


def paystack_signature(secret: str, raw: bytes) -> dict[str, str]:
    return {"x-paystack-signature": hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()}


def coinbase_signature(secret: str, raw: bytes) -> dict[str, str]:
    return {"X-CC-Webhook-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()}


def custom_signature(secret: str, raw: bytes) -> dict[str, str]:
    return {"X-Beacon-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()}


STRIPE_PAID = {
    "id": "evt_checkout_1",
    "type": "checkout.session.completed",
    "data": {
        "object": {
            "id": "cs_test_1",
            "client_reference_id": "TENANT",
            "customer": "cus_1",
            "subscription": "sub_1",
            "metadata": {"tenant_id": "TENANT", "plan_code": "TRADER"},
        }
    },
}


def paid_payload(tenant_id: str) -> dict:
    payload = json.loads(json.dumps(STRIPE_PAID))
    payload["data"]["object"]["client_reference_id"] = tenant_id
    payload["data"]["object"]["metadata"]["tenant_id"] = tenant_id
    return payload


def test_every_gateway_builds_a_checkout_request() -> None:
    common = dict(
        tenant_id="tenant-1",
        email="owner@example.com",
        plan_code="TRADER",
        plan_name="Trader",
        amount_cents=4900,
        currency="USD",
        interval="MONTH",
        success_url="https://beacon.test/done",
        cancel_url="https://beacon.test/cancel",
        reference="ref-1",
    )
    for provider in (gateways.STRIPE, gateways.PAYSTACK, gateways.COINBASE, gateways.CUSTOM):
        request = gateways.checkout_request(settings(), provider, **common)
        assert request.url.startswith("http"), provider
        assert request.redirect_keys, provider
        body = json.dumps(request.body)
        assert "tenant-1" in body and "TRADER" in body, provider

    stripe = gateways.checkout_request(settings(), gateways.STRIPE, **common)
    assert stripe.url == "https://api.stripe.com/v1/checkout/sessions"
    assert stripe.form is True
    assert stripe.body["line_items[0][price_data][unit_amount]"] == "4900"

    paystack = gateways.checkout_request(settings(), gateways.PAYSTACK, **common)
    assert paystack.url.endswith("/transaction/initialize")
    assert paystack.body["amount"] == 4900

    coinbase = gateways.checkout_request(settings(), gateways.COINBASE, **common)
    assert coinbase.body["local_price"]["amount"] == "49.00"

    custom = gateways.checkout_request(settings(), gateways.CUSTOM, **common)
    assert custom.url == "https://pay.example/checkout"


def test_only_configured_gateways_are_offered() -> None:
    only_stripe = settings(
        paystack_secret_key="",
        coinbase_commerce_api_key="",
        custom_gateway_checkout_url="",
    )
    codes = [item["code"] for item in billing.provider_options(only_stripe)["providers"]]
    assert codes == ["stripe"]

    closed = settings(billing_enabled=False)
    assert billing.provider_options(closed) == {
        "enabled": False,
        "default": "",
        "trial_days": 14,
        "providers": [],
    }


def test_webhook_signatures_for_each_provider() -> None:
    raw = b'{"hello":"world"}'
    config = settings()
    assert gateways.verify_webhook(config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert not gateways.verify_webhook(config, "stripe", stripe_signature("wrong", raw), raw)
    assert gateways.verify_webhook(config, "paystack", paystack_signature("whsec_paystack", raw), raw)
    assert not gateways.verify_webhook(config, "paystack", paystack_signature("wrong", raw), raw)
    assert gateways.verify_webhook(config, "coinbase", coinbase_signature("whsec_coinbase", raw), raw)
    assert not gateways.verify_webhook(config, "coinbase", coinbase_signature("wrong", raw), raw)
    assert gateways.verify_webhook(config, "custom", custom_signature("whsec_custom", raw), raw)
    assert not gateways.verify_webhook(config, "custom", custom_signature("wrong", raw), raw)
    assert not gateways.verify_webhook(config, "custom", {}, raw)


def test_paid_webhook_changes_the_snapshot_once() -> None:
    db, _ = make_db()
    tenant_id = register(db, "paid@example.com")
    db.commit()
    config = settings()
    raw = json.dumps(paid_payload(tenant_id)).encode()

    first = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert first["status"] == "applied", first
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    assert entitlement.plan_code == "TRADER"
    assert entitlement.status == "ACTIVE"
    assert entitlement.source == "PROVIDER"
    assert has_feature(entitlement, "exec.live") is True
    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    assert subscription.provider == "stripe"
    assert subscription.provider_customer_id == "cus_1"
    assert subscription.provider_subscription_id == "sub_1"

    again = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert again["status"] == "duplicate", again
    assert db.scalar(select(BillingWebhookEvent).where(BillingWebhookEvent.provider == "stripe")) is not None
    assert len(db.scalars(select(BillingWebhookEvent)).all()) == 1
    db.close()


def test_a_failed_event_is_retried_not_blocked(monkeypatch) -> None:
    db, _ = make_db()
    tenant_id = register(db, "retry@example.com")
    db.commit()
    config = settings()
    raw = json.dumps(paid_payload(tenant_id)).encode()
    real_apply = billing._apply

    def broken_apply(*args, **kwargs):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(billing, "_apply", broken_apply)
    first = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert first["status"] == "failed", first
    assert first["retryable"] is True
    row = db.scalar(select(BillingWebhookEvent))
    assert row is not None and row.status == "FAILED"
    assert db.get(TenantEntitlement, tenant_id).plan_code == "PAPER"

    # The provider sends the same event again. It must apply this time.
    monkeypatch.setattr(billing, "_apply", real_apply)
    second = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert second["status"] == "applied", second
    assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"
    rows = db.scalars(select(BillingWebhookEvent)).all()
    assert len(rows) == 1, rows
    assert rows[0].status == "APPLIED"
    assert rows[0].error is None
    db.close()


def test_paystack_renewal_cancel_and_failure_find_their_tenant() -> None:
    db, _ = make_db()
    tenant_id = register(db, "paystack@example.com")
    db.commit()
    config = settings()

    def send(event: str, data: dict) -> dict:
        raw = json.dumps({"event": event, "data": data}).encode()
        return billing.record_webhook(
            db, config, "paystack", paystack_signature("whsec_paystack", raw), raw
        )

    paid = send(
        "charge.success",
        {
            "id": 1,
            "reference": "ref_first",
            "amount": 4900,
            "currency": "USD",
            "metadata": {"tenant_id": tenant_id, "plan_code": "TRADER"},
            "customer": {"customer_code": "CUS_live", "email": "paystack@example.com"},
        },
    )
    assert paid["status"] == "applied", paid
    assert db.get(Subscription, tenant_id).provider_customer_id == "CUS_live"

    # A renewal charge has no metadata. The customer code finds the tenant.
    renewal = send(
        "charge.success",
        {
            "id": 2,
            "reference": "ref_renewal",
            "amount": 4900,
            "currency": "USD",
            "customer": {"customer_code": "CUS_live"},
        },
    )
    assert renewal["status"] == "applied", renewal
    assert renewal["tenant_id"] == tenant_id

    # A disabled subscription finds the tenant the same way and keeps the
    # current period, so the plan survives to its end.
    future = (datetime.now(UTC) + timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    canceled = send(
        "subscription.disable",
        {
            "subscription_code": "SUB_1",
            "customer": {"customer_code": "CUS_live"},
            "next_payment_date": future,
        },
    )
    assert canceled["status"] == "applied", canceled
    subscription = db.get(Subscription, tenant_id)
    assert subscription.cancel_at_period_end is True
    assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"

    # A failed invoice also carries no metadata, only the customer.
    failed = send(
        "invoice.payment_failed",
        {
            "id": 77,
            "subscription": {"subscription_code": "SUB_1"},
            "customer": {"customer_code": "CUS_live"},
        },
    )
    assert failed["status"] == "applied", failed
    assert db.get(Subscription, tenant_id).status == "PAST_DUE"
    db.close()


def test_invoice_paid_writes_one_invoice_row() -> None:
    db, _ = make_db()
    tenant_id = register(db, "invoice@example.com")
    db.commit()
    config = settings()
    payload = {
        "id": "evt_invoice_1",
        "type": "invoice.paid",
        "data": {
            "object": {
                "id": "in_1",
                "amount_paid": 4900,
                "currency": "usd",
                "hosted_invoice_url": "https://invoice.stripe.test/1",
                "invoice_pdf": "https://invoice.stripe.test/1.pdf",
                "customer": "cus_1",
                "subscription": "sub_1",
                "subscription_details": {"metadata": {"tenant_id": tenant_id, "plan_code": "TRADER"}},
            }
        },
    }
    raw = json.dumps(payload).encode()
    result = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "applied", result

    invoice = db.get(Invoice, {"provider": "stripe", "provider_invoice_id": "in_1"})
    assert invoice is not None
    assert invoice.tenant_id == tenant_id
    assert invoice.amount_cents == 4900
    assert invoice.currency == "USD"
    assert invoice.pdf_url.endswith(".pdf")
    assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"
    db.close()


def test_bad_signature_is_refused_and_stored_nowhere() -> None:
    db, _ = make_db()
    tenant_id = register(db, "bad@example.com")
    db.commit()
    config = settings()
    raw = json.dumps(paid_payload(tenant_id)).encode()
    with pytest.raises(PermissionError):
        billing.record_webhook(db, config, "stripe", {"Stripe-Signature": "t=1,v1=no"}, raw)
    assert db.scalars(select(BillingWebhookEvent)).all() == []
    assert db.get(TenantEntitlement, tenant_id).plan_code == "PAPER"
    db.close()


def test_webhook_for_a_closed_provider_is_refused() -> None:
    db, _ = make_db()
    tenant_id = register(db, "closed@example.com")
    db.commit()
    config = settings(billing_enabled=False)
    raw = json.dumps(paid_payload(tenant_id)).encode()
    with pytest.raises(billing.BillingError):
        billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    db.close()


def test_event_without_a_tenant_is_recorded_as_unmatched() -> None:
    db, _ = make_db()
    config = settings()
    payload = paid_payload("tenant-that-does-not-exist")
    raw = json.dumps(payload).encode()
    result = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "unmatched", result
    row = db.scalar(select(BillingWebhookEvent))
    assert row is not None and row.status == "FAILED"
    db.close()


def test_unmatched_event_is_adopted_when_the_tenant_later_matches() -> None:
    db, _ = make_db()
    tenant_id = register(db, "late-match@example.com")
    config = settings()
    payload = {
        "id": "evt_late_1",
        "event": "payment.paid",
        "plan_code": "TRADER",
        "customer_id": "cus_late",
        "subscription_id": "sub_late",
    }
    raw = json.dumps(payload).encode()
    headers = custom_signature("whsec_custom", raw)

    first = billing.record_webhook(db, config, "custom", headers, raw)
    assert first["status"] == "unmatched", first
    row = db.scalar(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt_late_1"
        )
    )
    assert row is not None and row.status == "FAILED" and row.tenant_id is None

    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    subscription.provider = "custom"
    subscription.provider_customer_id = "cus_late"
    subscription.provider_subscription_id = "sub_late"
    db.add(subscription)
    db.commit()

    second = billing.record_webhook(db, config, "custom", headers, raw)
    assert second["status"] == "applied", second
    assert second["tenant_id"] == tenant_id
    rows = db.scalars(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt_late_1"
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].tenant_id == tenant_id and rows[0].status == "APPLIED"
    assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"
    db.close()


def test_trial_is_once_and_ends_read_only() -> None:
    db, _ = make_db()
    tenant_id = register(db, "trial@example.com")
    db.commit()
    config = settings()
    started = billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")
    assert started["status"] == "TRIALING"
    assert db.get(TenantEntitlement, tenant_id).source == "TRIAL"
    assert has_feature(db.get(TenantEntitlement, tenant_id), "exec.auto") is True

    with pytest.raises(billing.BillingError):
        billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")

    later = datetime.now(UTC) + timedelta(days=30)
    result = billing.run_maintenance(db, config, now=later)
    assert result["trials_ended"] == 1, result
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement.plan_code == "PAPER"
    assert entitlement.status == "READ_ONLY"
    assert db.get(Subscription, tenant_id).status == "TRIAL_ENDED"
    db.close()


def test_paper_signal_trial_does_not_block_the_paid_plan_trial() -> None:
    db, _ = make_db()
    tenant_id = register(db, "signal-trial@example.com")
    db.commit()
    subscription = db.get(Subscription, tenant_id)
    if subscription is None:
        subscription = Subscription(tenant_id=tenant_id, plan_code="PAPER", status="ACTIVE", seats=1)
        db.add(subscription)
    # The Paper signal page sets trial_used while the account stays on Paper.
    subscription.status = "ACTIVE"
    subscription.trial_used = True
    subscription.trial_ends_at = datetime.now(UTC) + timedelta(days=10)
    db.add(subscription)
    db.commit()

    assert billing.trial_available(db, tenant_id) is True
    started = billing.start_trial(db, settings(), tenant_id=tenant_id, plan_code="TRADER")
    assert started["status"] == "TRIALING"
    assert started["trial_days"] == 14
    assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"
    db.close()


def test_trial_is_refused_while_on_a_paid_plan() -> None:
    db, _ = make_db()
    tenant_id = register(db, "paid-plan@example.com")
    db.commit()
    from app.services.plans import apply_plan

    apply_plan(db, tenant_id, "TRADER", status="ACTIVE", source="PLAN")
    db.commit()
    assert billing.trial_available(db, tenant_id) is False
    with pytest.raises(billing.BillingError):
        billing.start_trial(db, settings(), tenant_id=tenant_id, plan_code="DESK")
    db.close()


def test_paid_trial_cannot_be_restarted_after_downgrade() -> None:
    db, _ = make_db()
    tenant_id = register(db, "former-paid@example.com")
    db.commit()
    config = settings()
    billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")

    # The paid webhook clears the trial end date.
    raw = json.dumps(paid_payload(tenant_id)).encode()
    result = billing.record_webhook(
        db, config, "stripe", stripe_signature("whsec_stripe", raw), raw
    )
    assert result["status"] == "applied", result
    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    assert subscription.trial_used is True
    assert subscription.trial_ends_at is None

    # The paid period ends and the tenant returns to Paper.
    subscription.cancel_at_period_end = True
    subscription.current_period_end = datetime.now(UTC) + timedelta(days=1)
    db.add(subscription)
    db.commit()
    billing.run_maintenance(db, config, now=datetime.now(UTC) + timedelta(days=3))
    assert db.get(TenantEntitlement, tenant_id).plan_code == "PAPER"
    assert billing.trial_available(db, tenant_id) is False
    with pytest.raises(billing.BillingError):
        billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")
    db.close()


def test_dunning_sets_read_only_after_the_grace_days() -> None:
    db, _ = make_db()
    tenant_id = register(db, "dunning@example.com")
    db.commit()
    config = settings()
    raw = json.dumps(
        {
            "id": "evt_fail_1",
            "type": "invoice.payment_failed",
            "data": {
                "object": {
                    "id": "in_fail",
                    "customer": "cus_1",
                    "subscription": "sub_1",
                    "metadata": {"tenant_id": tenant_id, "plan_code": "TRADER"},
                }
            },
        }
    ).encode()
    billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None and subscription.status == "PAST_DUE"
    # During the grace days the plan still writes.
    assert db.get(TenantEntitlement, tenant_id).status == "ACTIVE"

    later = datetime.now(UTC) + timedelta(days=9)
    billing.run_maintenance(db, config, now=later)
    assert db.get(TenantEntitlement, tenant_id).status == "READ_ONLY"
    db.close()


def test_cancel_at_period_end_downgrades_when_the_period_closes() -> None:
    db, _ = make_db()
    tenant_id = register(db, "cancel@example.com")
    db.commit()
    config = settings()
    billing.start_trial(db, config, tenant_id=tenant_id, plan_code="DESK")
    subscription = db.get(Subscription, tenant_id)
    assert subscription is not None
    subscription.trial_ends_at = None
    subscription.status = "ACTIVE"
    subscription.cancel_at_period_end = True
    subscription.current_period_end = datetime.now(UTC) + timedelta(days=3)
    db.add(subscription)
    db.commit()

    soon = datetime.now(UTC) + timedelta(days=1)
    assert billing.run_maintenance(db, config, now=soon)["periods_closed"] == 0
    later = datetime.now(UTC) + timedelta(days=5)
    assert billing.run_maintenance(db, config, now=later)["periods_closed"] == 1
    assert db.get(TenantEntitlement, tenant_id).plan_code == "PAPER"
    db.close()


def test_scheduled_pass_ends_a_finished_trial_without_a_manual_call() -> None:
    db, factory = make_db()
    tenant_id = register(db, "scheduled@example.com")
    db.commit()
    config = settings()
    started = billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")
    assert started["status"] == "TRIALING"
    assert db.get(TenantEntitlement, tenant_id).status == "ACTIVE"

    # No admin calls the endpoint. The scheduled pass is the one the web
    # process runs on its own. This finished trial must end from that alone.
    subscription = db.get(Subscription, tenant_id)
    subscription.trial_ends_at = datetime.now(UTC) - timedelta(minutes=1)
    db.add(subscription)
    db.commit()

    result = asyncio.run(run_billing_maintenance_once(config, factory))
    assert result["trials_ended"] == 1, result
    db.expire_all()
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement.plan_code == "PAPER"
    assert entitlement.status == "READ_ONLY"
    assert db.get(Subscription, tenant_id).status == "TRIAL_ENDED"
    db.close()


def test_disabled_billing_gate_skips_the_scheduled_pass() -> None:
    db, factory = make_db()
    tenant_id = register(db, "disabled-scheduled@example.com")
    db.commit()
    config = settings(billing_enabled=False)
    assert billing_maintenance_enabled(config) is False
    billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")
    subscription = db.get(Subscription, tenant_id)
    subscription.trial_ends_at = datetime.now(UTC) - timedelta(minutes=1)
    db.add(subscription)
    db.commit()

    result = asyncio.run(run_billing_maintenance_once(config, factory))
    assert result["skipped"] == 1, result
    assert result["trials_ended"] == 0, result
    db.expire_all()
    assert db.get(Subscription, tenant_id).status == "TRIALING"
    assert db.get(TenantEntitlement, tenant_id).status == "ACTIVE"

    # The loop itself also stops at once, so it never waits or runs a pass.
    app = SimpleNamespace(state=SimpleNamespace(settings=config))
    asyncio.run(_background_billing_maintenance_loop(app))  # type: ignore[arg-type]
    assert db.get(Subscription, tenant_id).status == "TRIALING"
    db.close()


def test_a_run_already_in_progress_skips_a_second_pass() -> None:
    db, factory = make_db()
    tenant_id = register(db, "duplicate-scheduled@example.com")
    db.commit()
    config = settings()
    assert billing_maintenance_enabled(config) is True
    billing.start_trial(db, config, tenant_id=tenant_id, plan_code="TRADER")
    subscription = db.get(Subscription, tenant_id)
    subscription.trial_ends_at = datetime.now(UTC) - timedelta(minutes=1)
    db.add(subscription)
    db.commit()

    # Hold the run lock. This stands in for a pass already running, including
    # in another web process, which PostgreSQL also stops with its lock.
    assert app_main._billing_maintenance_run_lock.acquire(blocking=False) is True
    try:
        skipped = asyncio.run(run_billing_maintenance_once(config, factory))
    finally:
        app_main._billing_maintenance_run_lock.release()
    assert skipped["skipped"] == 1, skipped
    assert skipped["trials_ended"] == 0, skipped
    db.expire_all()
    assert db.get(Subscription, tenant_id).status == "TRIALING"

    # Once the other pass ends, the next pass runs and ends the trial.
    result = asyncio.run(run_billing_maintenance_once(config, factory))
    assert result["skipped"] == 0, result
    assert result["trials_ended"] == 1, result
    db.expire_all()
    assert db.get(Subscription, tenant_id).status == "TRIAL_ENDED"
    assert db.get(TenantEntitlement, tenant_id).status == "READ_ONLY"
    db.close()


def test_checkout_endpoint_returns_the_provider_link(monkeypatch) -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_client(db, "checkout@example.com")
    app_settings = client.app.state.settings
    for name, value in {
        "billing_enabled": True,
        "billing_provider": "stripe",
        "stripe_secret_key": "sk_test_value",
        "stripe_webhook_secret": "whsec_stripe",
    }.items():
        monkeypatch.setattr(app_settings, name, value)

    class Answer:
        ok = True
        status_code = 200

        @staticmethod
        def json() -> dict:
            return {"id": "cs_1", "url": "https://checkout.stripe.test/abc"}

    seen: list[dict] = []

    def fake_post(url, *, headers=None, data=None, json=None, timeout=None):
        seen.append({"url": url, "data": data, "headers": headers})
        return Answer()

    monkeypatch.setattr(billing, "_post", fake_post)

    refused = client.post("/api/billing/checkout", json={"plan_code": "TRADER"})
    assert refused.status_code == 401, refused.text

    answer = client.post("/api/billing/checkout", json={"plan_code": "TRADER"}, headers=headers)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["url"] == "https://checkout.stripe.test/abc"
    assert body["provider"] == "stripe"
    assert seen and seen[0]["url"].endswith("/v1/checkout/sessions")
    assert tenant_id in seen[0]["data"]

    free = client.post("/api/billing/checkout", json={"plan_code": "PAPER"}, headers=headers)
    assert free.status_code == 409, free.text

    providers = client.get("/api/billing/providers")
    assert providers.status_code == 200
    codes = [item["code"] for item in providers.json()["providers"]]
    assert "stripe" in codes
    client.__exit__(None, None, None)
    db.close()


def test_webhook_endpoint_verifies_and_applies() -> None:
    db, _ = make_db()
    client, _, tenant_id = signed_client(db, "hook@example.com")
    app_settings = client.app.state.settings
    app_settings.billing_enabled = True
    app_settings.stripe_secret_key = "sk_test_value"
    app_settings.stripe_webhook_secret = "whsec_stripe"
    app_settings.paystack_webhook_secret = "whsec_paystack"
    try:
        raw = json.dumps(paid_payload(tenant_id)).encode()
        refused = client.post("/api/billing/webhook/stripe", content=raw, headers={"Stripe-Signature": "t=1,v1=bad"})
        assert refused.status_code == 401, refused.text
        unknown = client.post("/api/billing/webhook/paypal", content=b"{}")
        assert unknown.status_code == 400, unknown.text

        accepted = client.post(
            "/api/billing/webhook/stripe",
            content=raw,
            headers=stripe_signature("whsec_stripe", raw),
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["status"] == "applied"
        assert db.get(TenantEntitlement, tenant_id).plan_code == "TRADER"
    finally:
        app_settings.billing_enabled = False
        app_settings.stripe_secret_key = ""
        app_settings.stripe_webhook_secret = ""
        app_settings.paystack_webhook_secret = ""
        client.__exit__(None, None, None)
        db.close()


def test_invoices_are_tenant_scoped() -> None:
    db, _ = make_db()
    client_a, headers_a, tenant_a = signed_client(db, "a@example.com")
    config = settings()
    raw = json.dumps(
        {
            "event": "charge.success",
            "data": {
                "id": 9001,
                "reference": "ref_a",
                "amount": 4900,
                "currency": "USD",
                "metadata": {"tenant_id": tenant_a, "plan_code": "TRADER"},
                "customer": {"customer_code": "CUS_a"},
            },
        }
    ).encode()
    result = billing.record_webhook(db, config, "paystack", paystack_signature("whsec_paystack", raw), raw)
    assert result["status"] == "applied", result

    own = client_a.get("/api/billing/invoices", headers=headers_a)
    assert own.status_code == 200, own.text
    assert own.json()["total"] == 1
    assert own.json()["items"][0]["provider"] == "paystack"
    client_a.__exit__(None, None, None)

    client_b, headers_b, _ = signed_client(db, "b@example.com")
    other = client_b.get("/api/billing/invoices", headers=headers_b)
    assert other.status_code == 200
    assert other.json()["total"] == 0
    client_b.__exit__(None, None, None)
    db.close()


def test_annual_checkout_uses_year_interval(monkeypatch) -> None:
    db, _ = make_db()
    client, headers, tenant_id = signed_client(db, "annual@example.com")
    app_settings = client.app.state.settings
    for name, value in {
        "billing_enabled": True,
        "billing_provider": "stripe",
        "stripe_secret_key": "sk_test_value",
        "stripe_webhook_secret": "whsec_stripe",
    }.items():
        monkeypatch.setattr(app_settings, name, value)

    class Answer:
        ok = True
        status_code = 200

        @staticmethod
        def json() -> dict:
            return {"id": "cs_annual", "url": "https://checkout.stripe.test/annual"}

    seen: list[dict] = []

    def fake_post(url, *, headers=None, data=None, json=None, timeout=None):
        seen.append({"url": url, "data": data})
        return Answer()

    monkeypatch.setattr(billing, "_post", fake_post)

    answer = client.post("/api/billing/checkout", json={"plan_code": "TRADER_ANNUAL"}, headers=headers)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["url"] == "https://checkout.stripe.test/annual"
    assert body["plan_code"] == "TRADER_ANNUAL"
    assert seen and "year" in seen[0]["data"].lower()
    client.__exit__(None, None, None)
    db.close()


def test_annual_paid_webhook_applies_annual_plan() -> None:
    db, _ = make_db()
    from app.services.plans import seed_plans

    seed_plans(db)
    db.commit()
    tenant_id = register(db, "annual-paid@example.com")
    db.commit()
    config = settings()
    payload = paid_payload(tenant_id)
    payload["data"]["object"]["metadata"]["plan_code"] = "TRADER_ANNUAL"
    raw = json.dumps(payload).encode()

    result = billing.record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "applied", result
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    assert entitlement.plan_code == "TRADER_ANNUAL"
    plan = db.get(Plan, "TRADER_ANNUAL")
    assert plan is not None
    assert plan.interval == "YEAR"
    db.close()
