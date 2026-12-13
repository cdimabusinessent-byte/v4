"""Payment gateways behind one small interface.

Beacon does not depend on one payment company. Four adapters cover the hosted
checkout providers it sells through:

* ``stripe`` - cards, a billing portal, and signed ``Stripe-Signature`` events.
* ``paystack`` - cards and bank transfer, signed ``x-paystack-signature`` (SHA512).
* ``coinbase`` - crypto through Coinbase Commerce, signed ``X-CC-Webhook-Signature``.
* ``custom`` - any hosted checkout that accepts a JSON POST and signs its
  webhook with a shared secret, for example Bybit Pay or an own gateway.

Each adapter does three things with no network of its own:

* :func:`checkout_request` builds the one HTTP request the server sends with
  its secret key. The browser never sees that key.
* :func:`verify_webhook` checks the provider signature over the raw body.
* :func:`parse_event` turns the provider payload into one :class:`BillingEvent`.

Card data and wallet keys never reach Beacon.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping

STRIPE = "stripe"
PAYSTACK = "paystack"
COINBASE = "coinbase"
CUSTOM = "custom"

GATEWAY_CODES: tuple[str, ...] = (STRIPE, PAYSTACK, COINBASE, CUSTOM)

# Event kinds the state machine acts on.
PAID = "PAID"
FAILED = "FAILED"
CANCELED = "CANCELED"
UPDATED = "UPDATED"
IGNORED = "IGNORED"

_STRIPE_API = "https://api.stripe.com"


@dataclass(frozen=True, slots=True)
class Gateway:
    code: str
    label: str
    description: str
    portal: bool = False
    trial: bool = True


GATEWAYS: dict[str, Gateway] = {
    STRIPE: Gateway(
        code=STRIPE,
        label="Card (Stripe)",
        description="Cards and wallets. Stripe hosts the checkout and the billing portal.",
        portal=True,
    ),
    PAYSTACK: Gateway(
        code=PAYSTACK,
        label="Paystack",
        description="Cards and bank transfer in Africa. Paystack hosts the checkout page.",
    ),
    COINBASE: Gateway(
        code=COINBASE,
        label="Crypto (Coinbase Commerce)",
        description="Pay in crypto from a Coinbase Commerce hosted charge.",
    ),
    CUSTOM: Gateway(
        code=CUSTOM,
        label="Custom gateway",
        description="Any hosted checkout with a signed webhook, for example Bybit Pay.",
    ),
}


@dataclass(frozen=True, slots=True)
class CheckoutRequest:
    """One outgoing HTTP request the server makes with its secret key."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] = field(default_factory=dict)
    form: bool = False
    redirect_keys: tuple[str, ...] = ("url",)


@dataclass(frozen=True, slots=True)
class BillingEvent:
    """One provider event, in the shape the state machine reads."""

    provider: str
    event_id: str
    kind: str
    tenant_id: str | None = None
    plan_code: str | None = None
    customer_id: str | None = None
    subscription_id: str | None = None
    status: str | None = None
    period_end: datetime | None = None
    cancel_at_period_end: bool | None = None
    invoice_id: str | None = None
    amount_cents: int | None = None
    currency: str | None = None
    hosted_url: str | None = None
    pdf_url: str | None = None


def _header(headers: Mapping[str, str], name: str) -> str:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return str(value)
    return ""


def _digest(secret: str, raw: bytes, algorithm: str = "sha256") -> str:
    return hmac.new(secret.encode(), raw, getattr(hashlib, algorithm)).hexdigest()


def _matches(expected: str, given: str) -> bool:
    return bool(expected) and bool(given) and hmac.compare_digest(expected, given)


def _iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), UTC)
    text = str(value).strip()
    if text.isdigit():
        return datetime.fromtimestamp(int(text), UTC)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _money(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def gateway_options(settings: Any) -> list[Gateway]:
    """The gateways this deployment can actually sell through."""
    if not getattr(settings, "billing_enabled", False):
        return []
    ready = {
        STRIPE: bool(settings.stripe_secret_key and settings.stripe_webhook_secret),
        PAYSTACK: bool(settings.paystack_secret_key and settings.paystack_webhook_secret),
        COINBASE: bool(settings.coinbase_commerce_api_key and settings.coinbase_commerce_webhook_secret),
        CUSTOM: bool(settings.custom_gateway_checkout_url and settings.custom_gateway_webhook_secret),
    }
    return [gateway for code, gateway in GATEWAYS.items() if ready.get(code)]


def is_enabled(settings: Any, provider: str) -> bool:
    return provider in {gateway.code for gateway in gateway_options(settings)}


def resolve_provider(settings: Any, requested: str | None) -> str:
    wanted = (requested or "").strip().lower()
    options = [gateway.code for gateway in gateway_options(settings)]
    if wanted and wanted in options:
        return wanted
    preferred = str(getattr(settings, "billing_provider", "") or "").strip().lower()
    if preferred in options:
        return preferred
    return options[0] if options else ""


def checkout_request(
    settings: Any,
    provider: str,
    *,
    tenant_id: str,
    email: str,
    plan_code: str,
    plan_name: str,
    amount_cents: int,
    currency: str,
    interval: str,
    success_url: str,
    cancel_url: str,
    reference: str,
) -> CheckoutRequest:
    """Build the provider request that opens a hosted checkout page."""
    currency = (currency or "USD").lower()
    months = 12 if (interval or "MONTH").upper().startswith("YEAR") else 1
    if provider == STRIPE:
        body = {
            "mode": "subscription",
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": tenant_id,
            "customer_email": email,
            "metadata[tenant_id]": tenant_id,
            "metadata[plan_code]": plan_code,
            "subscription_data[metadata][tenant_id]": tenant_id,
            "subscription_data[metadata][plan_code]": plan_code,
            "allow_promotion_codes": "true",
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": currency,
            "line_items[0][price_data][unit_amount]": str(amount_cents),
            "line_items[0][price_data][recurring][interval]": "month" if months == 1 else "year",
            "line_items[0][price_data][product_data][name]": f"Beacon {plan_name}",
        }
        return CheckoutRequest(
            url=f"{_STRIPE_API}/v1/checkout/sessions",
            headers={"Authorization": f"Bearer {settings.stripe_secret_key}"},
            body=body,
            form=True,
            redirect_keys=("url",),
        )
    if provider == PAYSTACK:
        base = str(settings.paystack_base_url or "https://api.paystack.co").rstrip("/")
        body = {
            "email": email,
            "amount": amount_cents,
            "currency": (currency or "usd").upper(),
            "reference": reference,
            "callback_url": success_url,
            "metadata": {
                "tenant_id": tenant_id,
                "plan_code": plan_code,
                "cancel_url": cancel_url,
            },
        }
        return CheckoutRequest(
            url=f"{base}/transaction/initialize",
            headers={"Authorization": f"Bearer {settings.paystack_secret_key}"},
            body=body,
            redirect_keys=("data", "authorization_url"),
        )
    if provider == COINBASE:
        base = str(settings.coinbase_commerce_base_url or "https://api.commerce.coinbase.com").rstrip("/")
        body = {
            "name": f"Beacon {plan_name}",
            "description": f"Beacon {plan_name} membership, {months} month period",
            "pricing_type": "fixed_price",
            "local_price": {"amount": f"{amount_cents / 100:.2f}", "currency": currency.upper()},
            "metadata": {"tenant_id": tenant_id, "plan_code": plan_code, "reference": reference},
            "redirect_url": success_url,
            "cancel_url": cancel_url,
        }
        return CheckoutRequest(
            url=f"{base}/charges",
            headers={
                "X-CC-Api-Key": settings.coinbase_commerce_api_key,
                "X-CC-Version": "2018-03-22",
            },
            body=body,
            redirect_keys=("data", "hosted_url"),
        )
    if provider == CUSTOM:
        keys = tuple(
            key
            for key in str(settings.custom_gateway_redirect_key or "url").split(".")
            if key.strip()
        ) or ("url",)
        headers = {}
        if settings.custom_gateway_api_key:
            headers["Authorization"] = f"Bearer {settings.custom_gateway_api_key}"
        body = {
            "tenant_id": tenant_id,
            "plan_code": plan_code,
            "plan_name": plan_name,
            "amount_cents": amount_cents,
            "currency": (currency or "usd").upper(),
            "interval": "YEAR" if months == 12 else "MONTH",
            "email": email,
            "reference": reference,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        return CheckoutRequest(
            url=str(settings.custom_gateway_checkout_url),
            headers=headers,
            body=body,
            redirect_keys=keys,
        )
    raise ValueError(f"Unknown payment provider: {provider}")


def portal_request(settings: Any, provider: str, *, customer_id: str, return_url: str) -> CheckoutRequest | None:
    """Build the request that opens the provider's own customer portal."""
    if provider == STRIPE and customer_id:
        return CheckoutRequest(
            url=f"{_STRIPE_API}/v1/billing_portal/sessions",
            headers={"Authorization": f"Bearer {settings.stripe_secret_key}"},
            body={"customer": customer_id, "return_url": return_url},
            form=True,
            redirect_keys=("url",),
        )
    if provider == CUSTOM and settings.custom_gateway_portal_url:
        url = str(settings.custom_gateway_portal_url)
        if customer_id:
            joiner = "&" if "?" in url else "?"
            url = f"{url}{joiner}customer={customer_id}"
        return CheckoutRequest(url=url, redirect_keys=())
    return None


def verify_webhook(settings: Any, provider: str, headers: Mapping[str, str], raw: bytes) -> bool:
    """Check the provider signature over the exact bytes that arrived."""
    if provider == STRIPE:
        secret = settings.stripe_webhook_secret
        header = _header(headers, "Stripe-Signature")
        parts = dict(
            item.split("=", 1) for item in header.split(",") if "=" in item
        )
        timestamp = parts.get("t", "")
        given = parts.get("v1", "")
        if not (secret and timestamp and given):
            return False
        return _matches(_digest(secret, f"{timestamp}.".encode() + raw), given)
    if provider == PAYSTACK:
        secret = settings.paystack_webhook_secret
        return _matches(
            _digest(secret, raw, "sha512"), _header(headers, "x-paystack-signature")
        )
    if provider == COINBASE:
        secret = settings.coinbase_commerce_webhook_secret
        return _matches(_digest(secret, raw), _header(headers, "X-CC-Webhook-Signature"))
    if provider == CUSTOM:
        secret = settings.custom_gateway_webhook_secret
        header_name = settings.custom_gateway_webhook_header or "X-Beacon-Signature"
        return _matches(_digest(secret, raw), _header(headers, header_name))
    return False


def _stripe_event(payload: dict[str, Any]) -> BillingEvent:
    kind_raw = str(payload.get("type") or "")
    data = _mapping(payload.get("data"))
    obj = _mapping(data.get("object"))
    event_id = str(payload.get("id") or obj.get("id") or "")
    metadata = _mapping(obj.get("metadata"))
    subscription_details = _mapping(obj.get("subscription_details"))
    details_metadata = _mapping(subscription_details.get("metadata"))
    tenant_id = (
        obj.get("client_reference_id")
        or metadata.get("tenant_id")
        or details_metadata.get("tenant_id")
    )
    plan_code = metadata.get("plan_code") or details_metadata.get("plan_code")
    customer = obj.get("customer")
    subscription = obj.get("subscription")
    if kind_raw == "checkout.session.completed":
        return BillingEvent(
            provider=STRIPE,
            event_id=event_id,
            kind=PAID,
            tenant_id=str(tenant_id) if tenant_id else None,
            plan_code=str(plan_code).upper() if plan_code else None,
            customer_id=str(customer) if customer else None,
            subscription_id=str(subscription) if subscription else None,
            status="ACTIVE",
        )
    if kind_raw in {"invoice.paid", "invoice.payment_succeeded"}:
        return BillingEvent(
            provider=STRIPE,
            event_id=event_id,
            kind=PAID,
            tenant_id=str(tenant_id) if tenant_id else None,
            plan_code=str(plan_code).upper() if plan_code else None,
            customer_id=str(customer) if customer else None,
            subscription_id=str(subscription) if subscription else None,
            status="ACTIVE",
            period_end=_iso(obj.get("period_end")) or _iso(obj.get("lines", {}).get("data", [{}])[0].get("period", {}).get("end") if isinstance(obj.get("lines"), dict) else None),
            invoice_id=str(obj.get("id") or "") or None,
            amount_cents=_money(obj.get("amount_paid")),
            currency=str(obj.get("currency") or "").upper() or None,
            hosted_url=obj.get("hosted_invoice_url"),
            pdf_url=obj.get("invoice_pdf"),
        )
    if kind_raw == "invoice.payment_failed":
        return BillingEvent(
            provider=STRIPE,
            event_id=event_id,
            kind=FAILED,
            tenant_id=str(tenant_id) if tenant_id else None,
            customer_id=str(customer) if customer else None,
            subscription_id=str(subscription) if subscription else None,
            status="PAST_DUE",
        )
    if kind_raw in {"customer.subscription.updated", "customer.subscription.created"}:
        return BillingEvent(
            provider=STRIPE,
            event_id=event_id,
            kind=UPDATED,
            tenant_id=str(tenant_id) if tenant_id else None,
            plan_code=str(plan_code).upper() if plan_code else None,
            customer_id=str(customer) if customer else None,
            subscription_id=str(obj.get("id") or "") or None,
            status=str(obj.get("status") or "").upper() or None,
            period_end=_iso(obj.get("current_period_end")),
            cancel_at_period_end=bool(obj.get("cancel_at_period_end")),
        )
    if kind_raw == "customer.subscription.deleted":
        return BillingEvent(
            provider=STRIPE,
            event_id=event_id,
            kind=CANCELED,
            tenant_id=str(tenant_id) if tenant_id else None,
            customer_id=str(customer) if customer else None,
            subscription_id=str(obj.get("id") or "") or None,
            status="CANCELED",
            period_end=_iso(obj.get("current_period_end")),
        )
    return BillingEvent(provider=STRIPE, event_id=event_id, kind=IGNORED)


def _paystack_customer(data: dict[str, Any]) -> str | None:
    """A Paystack customer reference, from any shape Paystack sends it in.

    A charge carries ``customer.customer_code``. A subscription event may
    carry only the email or the customer on the nested subscription. Any of
    them finds the tenant, so a renewal is never dropped.
    """
    raw = data.get("customer")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    customer = _mapping(raw)
    subscription = _mapping(data.get("subscription"))
    for candidate in (
        customer.get("customer_code"),
        customer.get("email"),
        data.get("email"),
        subscription.get("customer"),
    ):
        if candidate:
            return str(candidate)
    return None


def _paystack_event(payload: dict[str, Any]) -> BillingEvent:
    kind_raw = str(payload.get("event") or "")
    data = _mapping(payload.get("data"))
    metadata = _mapping(data.get("metadata")) or _mapping(_mapping(data.get("subscription")).get("metadata"))
    event_id = str(data.get("id") or data.get("reference") or data.get("subscription_code") or payload.get("event") or "")
    tenant_id = metadata.get("tenant_id")
    plan_code = metadata.get("plan_code")
    customer_id = _paystack_customer(data)
    if kind_raw == "charge.success":
        return BillingEvent(
            provider=PAYSTACK,
            event_id=event_id,
            kind=PAID,
            tenant_id=str(tenant_id) if tenant_id else None,
            plan_code=str(plan_code).upper() if plan_code else None,
            customer_id=customer_id,
            subscription_id=str(data.get("reference") or "") or None,
            status="ACTIVE",
            invoice_id=str(data.get("reference") or "") or None,
            amount_cents=_money(data.get("amount")),
            currency=str(data.get("currency") or "").upper() or None,
        )
    if kind_raw in {"invoice.create", "invoice.payment_failed"}:
        return BillingEvent(
            provider=PAYSTACK,
            event_id=event_id,
            kind=FAILED,
            tenant_id=str(tenant_id) if tenant_id else None,
            customer_id=customer_id,
            subscription_id=str(data.get("subscription_code") or "") or None,
            status="PAST_DUE",
        )
    if kind_raw in {"subscription.disable", "subscription.not_renew"}:
        return BillingEvent(
            provider=PAYSTACK,
            event_id=event_id,
            kind=CANCELED,
            tenant_id=str(tenant_id) if tenant_id else None,
            customer_id=customer_id,
            subscription_id=str(data.get("subscription_code") or "") or None,
            status="CANCELED",
            period_end=_iso(data.get("next_payment_date")),
        )
    return BillingEvent(provider=PAYSTACK, event_id=event_id, kind=IGNORED)


def _coinbase_event(payload: dict[str, Any]) -> BillingEvent:
    kind_raw = str(payload.get("event") or "")
    event_id = str(payload.get("id") or "")
    data = _mapping(payload.get("data"))
    metadata = _mapping(data.get("metadata"))
    pricing = _mapping(data.get("pricing"))
    local = _mapping(pricing.get("local"))
    tenant_id = metadata.get("tenant_id")
    plan_code = metadata.get("plan_code")
    if kind_raw in {"charge:confirmed", "charge:resolved"}:
        return BillingEvent(
            provider=COINBASE,
            event_id=event_id,
            kind=PAID,
            tenant_id=str(tenant_id) if tenant_id else None,
            plan_code=str(plan_code).upper() if plan_code else None,
            customer_id=str(metadata.get("customer_id") or "") or None,
            subscription_id=str(data.get("code") or "") or None,
            status="ACTIVE",
            invoice_id=str(data.get("code") or "") or None,
            amount_cents=_money(float(local.get("amount") or 0) * 100) if local.get("amount") else None,
            currency=str(local.get("currency") or "").upper() or None,
            hosted_url=data.get("hosted_url"),
        )
    if kind_raw in {"charge:failed", "charge:delayed", "charge:pending"}:
        return BillingEvent(
            provider=COINBASE,
            event_id=event_id,
            kind=FAILED if kind_raw == "charge:failed" else IGNORED,
            tenant_id=str(tenant_id) if tenant_id else None,
            status="PAST_DUE",
        )
    return BillingEvent(provider=COINBASE, event_id=event_id, kind=IGNORED)


def _custom_event(payload: dict[str, Any]) -> BillingEvent:
    kind_raw = str(payload.get("event") or payload.get("type") or "").lower()
    event_id = str(payload.get("id") or payload.get("event_id") or payload.get("reference") or "")
    tenant_id = payload.get("tenant_id")
    plan_code = payload.get("plan_code")
    kind = {
        "payment.paid": PAID,
        "payment.succeeded": PAID,
        "payment.failed": FAILED,
        "subscription.canceled": CANCELED,
        "subscription.updated": UPDATED,
    }.get(kind_raw, IGNORED)
    return BillingEvent(
        provider=CUSTOM,
        event_id=event_id,
        kind=kind,
        tenant_id=str(tenant_id) if tenant_id else None,
        plan_code=str(plan_code).upper() if plan_code else None,
        customer_id=str(payload.get("customer_id") or "") or None,
        subscription_id=str(payload.get("subscription_id") or "") or None,
        status=str(payload.get("status") or "").upper() or None,
        period_end=_iso(payload.get("current_period_end")),
        cancel_at_period_end=(
            bool(payload.get("cancel_at_period_end"))
            if payload.get("cancel_at_period_end") is not None
            else None
        ),
        invoice_id=str(payload.get("invoice_id") or "") or None,
        amount_cents=_money(payload.get("amount_cents")),
        currency=str(payload.get("currency") or "").upper() or None,
        hosted_url=payload.get("hosted_url"),
        pdf_url=payload.get("pdf_url"),
    )


_PARSERS = {
    STRIPE: _stripe_event,
    PAYSTACK: _paystack_event,
    COINBASE: _coinbase_event,
    CUSTOM: _custom_event,
}


def parse_event(provider: str, payload: dict[str, Any]) -> BillingEvent | None:
    """Normalize one provider payload. ``None`` means an unknown provider."""
    parser = _PARSERS.get(provider)
    if parser is None:
        return None
    event = parser(payload)
    if not event.event_id:
        return None
    return event
