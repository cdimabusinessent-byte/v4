from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class Plan(Base):
    """One sellable membership plan.

    The catalog is global data, not tenant data, so it has no row-level
    security policy. ``features_json`` and ``limits_json`` are the contract the
    rest of the application reads through ``app.services.plans``.
    """

    __tablename__ = "plans"

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    price_cents: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    interval: Mapped[str] = mapped_column(String(10), default="MONTH")
    features_json: Mapped[str] = mapped_column(Text, default="[]")
    limits_json: Mapped[str] = mapped_column(Text, default="{}")
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class Subscription(Base):
    """The current membership state of one tenant.

    The payment provider is the source of truth for money; this row is the
    source of truth for access. Only a webhook, a platform operator, or the
    plan service writes it.
    """

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("provider_subscription_id", name="uq_subscription_provider_id"),
    )

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    plan_code: Mapped[str] = mapped_column(ForeignKey("plans.code"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    provider: Mapped[str] = mapped_column(String(20), default="internal")
    provider_customer_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    seats: Mapped[int] = mapped_column(Integer, default=1)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    trial_used: Mapped[bool] = mapped_column(Boolean, default=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class BillingWebhookEvent(Base):
    """One received payment-provider event, so a replay changes nothing twice.

    The row is written before the event is applied. ``(provider,
    provider_event_id)`` is unique, so a provider retry hits the first row.
    """

    __tablename__ = "billing_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", name="uq_billing_event_provider_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), index=True)
    provider_event_id: Mapped[str] = mapped_column(String(160), index=True)
    kind: Mapped[str] = mapped_column(String(40), default="IGNORED", index=True)
    status: Mapped[str] = mapped_column(String(20), default="RECEIVED", index=True)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invoice(Base):
    """A copy of one provider invoice. The provider stays the source of truth."""

    __tablename__ = "invoices"
    __table_args__ = (
        PrimaryKeyConstraint("provider", "provider_invoice_id", name="pk_invoices"),
    )

    provider: Mapped[str] = mapped_column(String(20))
    provider_invoice_id: Mapped[str] = mapped_column(String(160))
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    status: Mapped[str] = mapped_column(String(20), default="PAID", index=True)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hosted_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class UsageCounter(Base):
    """Metered use of one feature inside one period, per tenant.

    The counter is server-side only. The browser never sends or increments it.
    """

    __tablename__ = "usage_counters"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "metric", "period_start", name="pk_usage_counters"),
    )

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    metric: Mapped[str] = mapped_column(String(60))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CreditBucket(Base):
    """Current credit balance for one tenant and one bucket.

    The request path reads this row. It is tenant-owned and RLS-protected.
    """

    __tablename__ = "credit_buckets"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "bucket", name="pk_credit_buckets"),
    )

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    bucket: Mapped[str] = mapped_column(String(20), primary_key=True)
    balance: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CreditTransaction(Base):
    """Audit trail for every credit change."""

    __tablename__ = "credit_transactions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True)
    bucket: Mapped[str] = mapped_column(String(20), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(80))
    ref_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


class ReferralCode(Base):
    """One referral code owned by a tenant/user."""

    __tablename__ = "referral_codes"
    __table_args__ = (
        UniqueConstraint("code", name="uq_referral_code_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


class ReferralAttribution(Base):
    """A referred account and its confirmation state."""

    __tablename__ = "referral_attributions"
    __table_args__ = (
        UniqueConstraint("referred_tenant_id", "referred_user_id", name="uq_referral_attribution_referred"),
        UniqueConstraint("first_invoice_id", name="uq_referral_attribution_invoice"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    referrer_tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    referrer_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True)
    referred_tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    referred_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    first_invoice_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    signed_up_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


class ReferralReward(Base):
    """One earned 10% membership renewal reward from 10 confirmed referrals.

    The row is created once per referrer tenant when the confirmed count
    reaches the target. It stays ``earned`` until a paid plan invoice applies
    it, or until it expires. One invoice can apply one reward.
    """

    __tablename__ = "referral_rewards"
    __table_args__ = (
        UniqueConstraint("applied_invoice_id", name="uq_referral_reward_applied_invoice"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True)
    percent: Mapped[int] = mapped_column(Integer, default=10)
    status: Mapped[str] = mapped_column(String(20), default="earned", index=True)
    earned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_invoice_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class CreditPack(Base):
    """A purchased top-up pack."""

    __tablename__ = "credit_packs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    pack_code: Mapped[str] = mapped_column(String(20))
    bucket: Mapped[str] = mapped_column(String(20))
    credits: Mapped[int] = mapped_column(Integer)
    price_cents: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    purchased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
