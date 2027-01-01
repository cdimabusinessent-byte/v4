"""User live strategy downgrade rule (docs/USER_STRATEGY_ON_MT5_PLAN.md, Phase 2).

When a tenant is downgraded, cancelled, or set read-only, every active
user_live config is deactivated, its reason is saved, and an audit event is
written. A paid-to-paid plan change keeps active configs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.models import (
    Base,
    Mt5Profile,
    StrategyConfig,
    Subscription,
    Tenant,
    TenantAuditEvent,
    TenantEntitlement,
)
from app.services import billing
from app.services.plans import apply_plan
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import TenantScope

TENANT_ID = "downgrade-tenant"


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Tenant(id=TENANT_ID, name="Downgrade Tenant", status="ACTIVE"))
    session.add(TenantEntitlement(tenant_id=TENANT_ID, plan_code="TRADER", status="ACTIVE"))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def scope() -> TenantScope:
    return TenantScope(tenant_id=TENANT_ID, actor_user_id=1, role="OWNER")


@pytest.fixture()
def service() -> StrategyConfigService:
    return StrategyConfigService(get_settings())


def _billing_settings() -> SimpleNamespace:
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
        paystack_secret_key="",
        paystack_webhook_secret="",
        paystack_base_url="",
        coinbase_commerce_api_key="",
        coinbase_commerce_webhook_secret="",
        coinbase_commerce_base_url="",
        custom_gateway_name="",
        custom_gateway_checkout_url="",
        custom_gateway_portal_url="",
        custom_gateway_api_key="",
        custom_gateway_webhook_secret="",
        custom_gateway_webhook_header="",
        custom_gateway_redirect_key="",
    )


def _stripe_signature(secret: str, raw: bytes) -> dict[str, str]:
    stamp = "1734000000"
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return {"Stripe-Signature": f"t={stamp},v1={digest}"}


def _profile(db, label: str, login: int) -> Mt5Profile:
    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label=label,
        login=login,
        password_encrypted="x",
        server="Demo-Server",
        verified_trade_mode=0,
        verified_login=login,
        verified_server="Demo-Server",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return profile


def _activate_live(db, service, scope, name: str, strategy: str, profile: Mt5Profile) -> dict:
    created = service.create_user_live_config(
        db, scope, name=name, strategy_names=[strategy]
    )
    return service.activate_user_live_config(db, scope, created["id"], profile.id)


def _audit_events(db, config_id: int) -> list[TenantAuditEvent]:
    return list(
        db.scalars(
            select(TenantAuditEvent)
            .where(
                TenantAuditEvent.tenant_id == TENANT_ID,
                TenantAuditEvent.resource_type == "STRATEGY_CONFIG",
                TenantAuditEvent.resource_id == str(config_id),
            )
            .order_by(TenantAuditEvent.id.asc())
        ).all()
    )


def test_downgrade_deactivates_every_active_user_live_config(db, scope, service):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    profile_one = _profile(db, "Profile one", 1001)
    profile_two = _profile(db, "Profile two", 1002)
    first = _activate_live(db, service, scope, "Live one", "breakout", profile_one)
    second = _activate_live(db, service, scope, "Live two", "momentum", profile_two)
    # An inactive user live config stays inactive and keeps its reason.
    inactive = service.create_user_live_config(
        db, scope, name="Live saved", strategy_names=["grid"]
    )
    # The other tracks stay untouched.
    default = service.ensure_beacon_default(db, scope)
    paper = service.create_user_paper_config(
        db, scope, name="Paper stays", strategy_names=["breakout"]
    )

    apply_plan(db, TENANT_ID, "PAPER")
    db.commit()

    for payload in (first, second):
        row = db.get(StrategyConfig, payload["id"])
        assert row.status == "inactive"
        assert row.live_disabled_reason == "plan_downgrade"
        events = _audit_events(db, row.id)
        assert [event.action for event in events] == [
            "STRATEGY_CONFIG_CREATED",
            "STRATEGY_CONFIG_ACTIVATED",
            "STRATEGY_CONFIG_DEACTIVATED",
        ]
        details = json.loads(events[-1].details_json)
        assert details["track"] == "user_live"
        assert details["reason"] == "plan_downgrade"
        assert details["trigger"] == "plan_change"

    saved_row = db.get(StrategyConfig, inactive["id"])
    assert saved_row.status == "inactive"
    assert saved_row.live_disabled_reason is None
    assert len(_audit_events(db, inactive["id"])) == 1
    assert db.get(StrategyConfig, default["id"]).status == "active"
    assert db.get(StrategyConfig, paper["id"]).status == "active"
    assert service.get_active_user_live_config(db, scope, profile_one.id) is None
    assert service.get_active_user_live_config(db, scope, profile_two.id) is None


def test_paid_to_paid_plan_change_keeps_user_live_configs_active(db, scope, service):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    profile = _profile(db, "Profile one", 1001)
    live = _activate_live(db, service, scope, "Live one", "breakout", profile)

    apply_plan(db, TENANT_ID, "DESK")
    db.commit()
    row = db.get(StrategyConfig, live["id"])
    assert row.status == "active"
    assert row.live_disabled_reason is None
    assert [event.action for event in _audit_events(db, row.id)] == [
        "STRATEGY_CONFIG_CREATED",
        "STRATEGY_CONFIG_ACTIVATED",
    ]


def test_read_only_status_deactivates_user_live_configs(db, scope, service):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    profile = _profile(db, "Profile one", 1001)
    live = _activate_live(db, service, scope, "Live one", "breakout", profile)

    apply_plan(db, TENANT_ID, "TRADER", status="READ_ONLY")
    db.commit()
    row = db.get(StrategyConfig, live["id"])
    assert row.status == "inactive"
    assert row.live_disabled_reason == "plan_inactive"
    assert _audit_events(db, row.id)[-1].action == "STRATEGY_CONFIG_DEACTIVATED"


def test_billing_cancel_webhook_deactivates_user_live_configs_at_once(db, scope, service):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    profile = _profile(db, "Profile one", 1001)
    live = _activate_live(db, service, scope, "Live one", "breakout", profile)

    # Give the subscription provider ids so the webhook resolves the tenant.
    subscription = db.get(Subscription, TENANT_ID)
    subscription.provider = "stripe"
    subscription.provider_customer_id = "cus_1"
    subscription.provider_subscription_id = "sub_1"
    db.add(subscription)
    db.commit()

    future = (datetime.now(UTC) + timedelta(days=20)).isoformat()
    raw = json.dumps(
        {
            "id": "evt_cancel_1",
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "id": "sub_1",
                    "customer": "cus_1",
                    "current_period_end": future,
                    "metadata": {"tenant_id": TENANT_ID, "plan_code": "TRADER"},
                }
            },
        }
    ).encode()
    result = billing.record_webhook(
        db,
        _billing_settings(),
        "stripe",
        _stripe_signature("whsec_stripe", raw),
        raw,
    )
    assert result["status"] == "applied", result

    # The paid period still runs, but user live strategies are already off.
    assert db.get(TenantEntitlement, TENANT_ID).plan_code == "TRADER"
    row = db.get(StrategyConfig, live["id"])
    assert row.status == "inactive"
    assert row.live_disabled_reason == "subscription_canceled"
    events = _audit_events(db, row.id)
    assert events[-1].action == "STRATEGY_CONFIG_DEACTIVATED"
    details = json.loads(events[-1].details_json)
    assert details["reason"] == "subscription_canceled"
    assert details["trigger"] == "plan_change"


def test_dunning_read_only_deactivates_user_live_configs(db, scope, service):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    profile = _profile(db, "Profile one", 1001)
    live = _activate_live(db, service, scope, "Live one", "breakout", profile)

    billing._set_entitlement_status(db, TENANT_ID, "READ_ONLY")
    db.commit()
    row = db.get(StrategyConfig, live["id"])
    assert row.status == "inactive"
    assert row.live_disabled_reason == "plan_inactive"
    assert _audit_events(db, row.id)[-1].action == "STRATEGY_CONFIG_DEACTIVATED"
