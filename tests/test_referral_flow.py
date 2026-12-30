"""End-to-end referral flow: signup code -> paid webhook -> bonus once."""

from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import (
    AppUser,
    Base,
    BillingWebhookEvent,
    ReferralAttribution,
    Subscription,
    TenantEntitlement,
)
from app.schemas import MobileAuthRegisterRequest
from app.services import billing
from app.services.auth import MobileAuthService
from app.services.credits import balances
from app.services.plans import apply_plan
from app.services.referrals import (
    attribute_referral,
    confirm_paid_referral,
    create_referral_code,
    earned_reward,
    mark_reward_applied,
    referral_progress,
    referral_summary,
    reject_referral,
    reward_discount_cents,
)
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def settings() -> SimpleNamespace:
    return SimpleNamespace(
        billing_enabled=True,
        billing_provider="stripe",
        billing_public_url="https://beacon.test",
        billing_trial_days=14,
        billing_dunning_grace_days=7,
        request_timeout_seconds=5.0,
        stripe_secret_key="sk_test_value",
        stripe_webhook_secret="whsec_stripe",
        stripe_portal_return_url="",
        paystack_secret_key="sk_paystack",
        paystack_webhook_secret="whsec_paystack",
        paystack_base_url="https://api.paystack.co",
        coinbase_commerce_api_key="cc_key",
        coinbase_commerce_webhook_secret="whsec_coinbase",
        coinbase_commerce_base_url="https://api.commerce.coinbase.com",
        custom_gateway_name="Custom gateway",
        custom_gateway_checkout_url="https://pay.example/checkout",
        custom_gateway_portal_url="",
        custom_gateway_api_key="custom_key",
        custom_gateway_webhook_secret="whsec_custom",
        custom_gateway_webhook_header="X-Beacon-Signature",
        custom_gateway_redirect_key="url",
    )


def stripe_signature(raw: bytes) -> dict[str, str]:
    stamp = "1734000000"
    digest = hmac.new(
        b"whsec_stripe",
        f"{stamp}.".encode() + raw,
        hashlib.sha256,
    ).hexdigest()
    return {"Stripe-Signature": f"t={stamp},v1={digest}"}


def register(db: Session, email: str, referral_code: str | None = None) -> tuple[str, int]:
    MobileAuthService().register_user(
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
    return user.tenant_id, user.id


def paid_payload(tenant_id: str, event_id: str) -> dict:
    return {
        "id": event_id,
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": f"cs_{event_id}",
                "client_reference_id": tenant_id,
                "customer": f"cus_{tenant_id}",
                "subscription": f"sub_{tenant_id}",
                "metadata": {"tenant_id": tenant_id, "plan_code": "TRADER"},
            }
        },
    }


def deliver_paid(db: Session, tenant_id: str, event_id: str) -> dict:
    raw = json.dumps(paid_payload(tenant_id, event_id)).encode()
    return billing.record_webhook(
        db,
        settings(),
        "stripe",
        stripe_signature(raw),
        raw,
    )


def test_referral_signup_paid_webhook_confirms_and_grants_once() -> None:
    db = make_db()
    referrer_tenant, referrer_user = register(db, "referrer@example.com")
    code = create_referral_code(db, referrer_tenant, referrer_user)
    assert code
    before = balances(
        db,
        TenantScope(tenant_id=referrer_tenant, actor_user_id=referrer_user, role="OWNER"),
    )

    # The invited account signs up with the code.
    referred_tenant, _ = register(db, "referred@example.com", referral_code=code)
    attribution = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant
        )
    )
    assert attribution is not None
    assert attribution.referrer_tenant_id == referrer_tenant
    assert attribution.status == "pending"
    assert referral_summary(db, referrer_tenant)["pending"] == 1

    # The paid webhook confirms the referral and adds the 100-credit bonus.
    result = deliver_paid(db, referred_tenant, "evt_ref_paid_1")
    assert result["status"] == "applied", result
    assert result["tenant_id"] == referred_tenant

    db.expire_all()
    attribution = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant
        )
    )
    assert attribution is not None and attribution.status == "confirmed"
    assert attribution.first_invoice_id == "evt_ref_paid_1"
    assert db.get(TenantEntitlement, referred_tenant).plan_code == "TRADER"
    assert db.scalar(
        select(Subscription).where(Subscription.tenant_id == referred_tenant)
    ).provider == "stripe"

    summary = referral_summary(db, referrer_tenant)
    assert summary == {"total": 1, "pending": 0, "confirmed": 1, "rejected": 0}
    after = balances(
        db,
        TenantScope(tenant_id=referrer_tenant, actor_user_id=referrer_user, role="OWNER"),
    )
    assert after == {
        "trading": before["trading"] + 40,
        "companion": before["companion"] + 30,
        "learning": before["learning"] + 20,
        "research": before["research"] + 10,
    }

    # A replay changes nothing, and the paid invoice cannot grant twice.
    replay = deliver_paid(db, referred_tenant, "evt_ref_paid_1")
    assert replay["status"] == "duplicate", replay
    assert confirm_paid_referral(
        db,
        referred_tenant,
        invoice_id="evt_ref_paid_1",
    ) == 0
    assert balances(
        db,
        TenantScope(tenant_id=referrer_tenant, actor_user_id=referrer_user, role="OWNER"),
    ) == after
    assert db.scalars(
        select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider_event_id == "evt_ref_paid_1"
        )
    ).all() != []
    db.close()


def test_self_referral_and_rejected_referral_do_not_pay() -> None:
    db = make_db()
    referrer_tenant, referrer_user = register(db, "owner@example.com")
    code = create_referral_code(db, referrer_tenant, referrer_user)
    before = balances(
        db,
        TenantScope(tenant_id=referrer_tenant, actor_user_id=referrer_user, role="OWNER"),
    )

    assert attribute_referral(
        db,
        code=code,
        referred_tenant_id=referrer_tenant,
        referred_user_id=referrer_user,
    ) is None

    rejected_tenant, _ = register(db, "rejected@example.com", referral_code=code)
    assert referral_summary(db, referrer_tenant)["pending"] == 1
    reject_referral(db, rejected_tenant, "test rejection")
    assert referral_summary(db, referrer_tenant) == {
        "total": 1,
        "pending": 0,
        "confirmed": 0,
        "rejected": 1,
    }

    result = deliver_paid(db, rejected_tenant, "evt_rejected_paid_1")
    assert result["status"] == "applied", result
    assert confirm_paid_referral(
        db,
        rejected_tenant,
        invoice_id="evt_rejected_paid_1",
    ) == 0
    assert referral_summary(db, referrer_tenant) == {
        "total": 1,
        "pending": 0,
        "confirmed": 0,
        "rejected": 1,
    }
    assert balances(
        db,
        TenantScope(tenant_id=referrer_tenant, actor_user_id=referrer_user, role="OWNER"),
    ) == before
    db.close()


def test_ten_confirmed_referrals_earn_one_renewal_reward() -> None:
    from app.models import ReferralReward

    db = make_db()
    referrer_tenant, referrer_user = register(db, "reward-referrer@example.com")
    code = create_referral_code(db, referrer_tenant, referrer_user)
    for index in range(10):
        referred_tenant, _ = register(db, f"reward-{index}@example.com", referral_code=code)
        apply_plan(db, referred_tenant, "TRADER", status="ACTIVE", source="PROVIDER")
        db.commit()
        assert confirm_paid_referral(db, referred_tenant, invoice_id=f"inv-reward-{index}") == 100
    progress = referral_progress(db, referrer_tenant)
    assert progress["confirmed"] == 10
    assert progress["left"] == 0
    assert progress["reward_status"] == "earned"
    assert progress["reward"]["percent"] == 10
    rows = db.scalars(select(ReferralReward).where(ReferralReward.tenant_id == referrer_tenant)).all()
    assert len(rows) == 1
    reward = earned_reward(db, referrer_tenant)
    assert reward is not None and reward["status"] == "earned"
    assert reward_discount_cents(4900, 10) == 4410
    # One reward only: applying it once clears it, and a repeat does nothing.
    assert mark_reward_applied(db, referrer_tenant, "inv-renew-1") is True
    assert mark_reward_applied(db, referrer_tenant, "inv-renew-1") is False
    assert earned_reward(db, referrer_tenant) is None
    assert referral_progress(db, referrer_tenant)["reward_status"] == "applied"
    rows = db.scalars(select(ReferralReward)).all()
    assert len(rows) == 1
    assert rows[0].applied_invoice_id == "inv-renew-1"
    db.close()


def test_referral_failure_keeps_paid_plan_and_restores_tenant(monkeypatch) -> None:
    db = make_db()
    referrer_tenant, referrer_user = register(db, "fail-referrer@example.com")
    code = create_referral_code(db, referrer_tenant, referrer_user)
    referred_tenant, _ = register(db, "fail-referred@example.com", referral_code=code)

    def broken_grant(*args, **kwargs):
        raise RuntimeError("credits unavailable")

    monkeypatch.setattr("app.services.referrals.grant_referral_bonus", broken_grant)
    result = deliver_paid(db, referred_tenant, "evt_ref_fail_1")
    assert result["status"] == "applied", result
    assert result["tenant_id"] == referred_tenant

    # The paid plan is saved before referral confirmation.
    assert db.get(TenantEntitlement, referred_tenant).plan_code == "TRADER"
    assert db.info.get("tenant_id") == referred_tenant
    attribution = db.scalar(
        select(ReferralAttribution).where(
            ReferralAttribution.referred_tenant_id == referred_tenant
        )
    )
    assert attribution is not None and attribution.status == "pending"
    assert referral_summary(db, referrer_tenant)["pending"] == 1
    db.close()
