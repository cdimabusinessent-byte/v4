"""Add RLS lookup policies for the billing webhook path.

Revision ID: 20261230_000068_billing_webhook_rls
Revises: 20261230_000067_referral_rls
Create Date: 2026-12-30

The webhook has no signed-in user. It learns a tenant from the provider event
or from a known provider customer/subscription id.

* ``subscriptions`` gets a narrow SELECT policy for one exact provider plus
  ``provider_customer_id`` or ``provider_subscription_id``. The values come
  from transaction-local ``app.billing_*`` settings that the service clears
  after the lookup.
* ``billing_webhook_events`` gets a policy for rows with no tenant (ignored or
  unmatched events). It applies only while the transaction-local
  ``app.billing_inbox`` setting is ``unmatched``.

The migration is a no-op on SQLite.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000068_billing_webhook_rls"
down_revision = "20261230_000067_referral_rls"
branch_labels = None
depends_on = None

PROVIDER = "current_setting('app.billing_provider', true)"
CUSTOMER = "current_setting('app.billing_customer_id', true)"
SUBSCRIPTION = "current_setting('app.billing_subscription_id', true)"
INBOX = "current_setting('app.billing_inbox', true)"

POLICIES = (
    ("beacon_billing_tenant_lookup", "subscriptions"),
    ("beacon_billing_unmatched_inbox", "billing_webhook_events"),
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(sa.text('DROP POLICY IF EXISTS beacon_billing_tenant_lookup ON "subscriptions"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_billing_tenant_lookup ON "subscriptions" '
            "FOR SELECT USING ("
            f"provider = {PROVIDER} AND ("
            f"(provider_customer_id = {CUSTOMER} AND {CUSTOMER} <> '') OR "
            f"(provider_subscription_id = {SUBSCRIPTION} AND {SUBSCRIPTION} <> '')"
            "))"
        )
    )

    op.execute(sa.text('DROP POLICY IF EXISTS beacon_billing_unmatched_inbox ON "billing_webhook_events"'))
    op.execute(
        sa.text(
            'CREATE POLICY beacon_billing_unmatched_inbox ON "billing_webhook_events" '
            f"FOR ALL USING (tenant_id IS NULL AND {INBOX} = 'unmatched') "
            f"WITH CHECK (tenant_id IS NULL AND {INBOX} = 'unmatched')"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for name, table in POLICIES:
        op.execute(sa.text(f'DROP POLICY IF EXISTS {name} ON "{table}"'))
