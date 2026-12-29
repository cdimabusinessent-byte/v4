"""Top-up checkout and webhook grant tests."""

import hashlib
import hmac
import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, CreditBucket, CreditPack
from app.services import billing
from app.services.billing import record_webhook

PASSWORD = "correct-horse-battery-staple"


def make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def settings():
    from types import SimpleNamespace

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


def stripe_signature(secret, raw):
    stamp = "1734000000"
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return {"Stripe-Signature": f"t={stamp},v1={digest}"}


def test_topup_webhook_grants_credits_once():
    db, _ = make_db()
    tenant_id = "tenant-topup"
    from app.models import Tenant

    db.add(Tenant(id=tenant_id, name="t", kind="PERSONAL", status="ACTIVE"))
    db.commit()

    pack = CreditPack(tenant_id=tenant_id, pack_code="small", bucket="trading", credits=250, price_cents=500, status="pending")
    db.add(pack)
    db.commit()
    pack_id = pack.id

    event = {
        "id": "evt_topup_1",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_topup_1",
                "client_reference_id": tenant_id,
                "customer": "cus_1",
                "metadata": {"tenant_id": tenant_id, "plan_code": f"TOPUP:{pack_id}"},
            }
        },
    }
    raw = json.dumps(event).encode()
    config = settings()
    result = record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert result["status"] == "applied"

    bucket = db.get(CreditBucket, {"tenant_id": tenant_id, "bucket": "trading"})
    assert bucket is not None
    assert bucket.balance == 250

    pack = db.scalar(__import__("sqlalchemy").select(CreditPack).where(CreditPack.tenant_id == tenant_id))
    assert pack.status == "granted"


def test_topup_webhook_replay_is_idempotent():
    db, _ = make_db()
    tenant_id = "tenant-topup-2"
    from app.models import Tenant

    db.add(Tenant(id=tenant_id, name="t", kind="PERSONAL", status="ACTIVE"))
    db.commit()

    pack = CreditPack(tenant_id=tenant_id, pack_code="small", bucket="trading", credits=250, price_cents=500, status="pending")
    db.add(pack)
    db.commit()
    pack_id = pack.id

    event = {
        "id": "evt_topup_2",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": "cs_topup_2",
                "client_reference_id": tenant_id,
                "customer": "cus_2",
                "metadata": {"tenant_id": tenant_id, "plan_code": f"TOPUP:{pack_id}"},
            }
        },
    }
    raw = json.dumps(event).encode()
    config = settings()
    first = record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert first["status"] == "applied"

    second = record_webhook(db, config, "stripe", stripe_signature("whsec_stripe", raw), raw)
    assert second["status"] == "duplicate"

    bucket = db.get(CreditBucket, {"tenant_id": tenant_id, "bucket": "trading"})
    assert bucket.balance == 250
