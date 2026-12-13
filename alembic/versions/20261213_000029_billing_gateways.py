"""Add the webhook inbox, the invoice mirror, and the trial flag (M4).

Revision ID: 20261213_000029_billing_gateways
Revises: 20261213_000028_usage_counters
Create Date: 2026-12-13

What this migration does:

* creates ``billing_webhook_events``, the inbox that makes a provider retry
  change nothing twice;
* creates ``invoices``, a copy of the provider's invoices for the billing page;
* adds ``subscriptions.trial_used``, so a tenant gets one trial;
* gives both new tables a forced row-level security policy on PostgreSQL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261213_000029_billing_gateways"
down_revision = "20261213_000028_usage_counters"
branch_labels = None
depends_on = None

TENANT_TABLES = ("billing_webhook_events", "invoices")


def upgrade() -> None:
    op.create_table(
        "billing_webhook_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("provider_event_id", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False, server_default="IGNORED"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="RECEIVED"),
        sa.Column("tenant_id", sa.String(length=36), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error", sa.String(length=255), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "provider_event_id", name="uq_billing_event_provider_id"),
    )
    op.create_index("ix_billing_webhook_events_provider", "billing_webhook_events", ["provider"])
    op.create_index("ix_billing_webhook_events_provider_event_id", "billing_webhook_events", ["provider_event_id"])
    op.create_index("ix_billing_webhook_events_kind", "billing_webhook_events", ["kind"])
    op.create_index("ix_billing_webhook_events_status", "billing_webhook_events", ["status"])
    op.create_index("ix_billing_webhook_events_tenant_id", "billing_webhook_events", ["tenant_id"])

    op.create_table(
        "invoices",
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("provider_invoice_id", sa.String(length=160), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PAID"),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hosted_url", sa.String(length=500), nullable=True),
        sa.Column("pdf_url", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("provider", "provider_invoice_id", name="pk_invoices"),
    )
    op.create_index("ix_invoices_tenant_id", "invoices", ["tenant_id"])
    op.create_index("ix_invoices_status", "invoices", ["status"])
    op.create_index("ix_invoices_created_at", "invoices", ["created_at"])

    bind = op.get_bind()
    if "subscriptions" in sa.inspect(bind).get_table_names():
        columns = {column["name"] for column in sa.inspect(bind).get_columns("subscriptions")}
        if "trial_used" not in columns:
            op.add_column(
                "subscriptions",
                sa.Column("trial_used", sa.Boolean(), nullable=False, server_default=sa.false()),
            )

    if bind.dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"'))
            op.execute(
                sa.text(
                    f"CREATE POLICY beacon_tenant_isolation ON \"{table}\" "
                    "USING (tenant_id = current_setting('app.tenant_id', true)) "
                    "WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    if "subscriptions" in sa.inspect(bind).get_table_names():
        columns = {column["name"] for column in sa.inspect(bind).get_columns("subscriptions")}
        if "trial_used" in columns:
            with op.batch_alter_table("subscriptions") as batch:
                batch.drop_column("trial_used")
    op.drop_index("ix_invoices_created_at", table_name="invoices")
    op.drop_index("ix_invoices_status", table_name="invoices")
    op.drop_index("ix_invoices_tenant_id", table_name="invoices")
    op.drop_table("invoices")
    op.drop_index("ix_billing_webhook_events_tenant_id", table_name="billing_webhook_events")
    op.drop_index("ix_billing_webhook_events_status", table_name="billing_webhook_events")
    op.drop_index("ix_billing_webhook_events_kind", table_name="billing_webhook_events")
    op.drop_index("ix_billing_webhook_events_provider_event_id", table_name="billing_webhook_events")
    op.drop_index("ix_billing_webhook_events_provider", table_name="billing_webhook_events")
    op.drop_table("billing_webhook_events")
