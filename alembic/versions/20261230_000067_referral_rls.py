"""Enable forced RLS on the referral tables.

Revision ID: 20261230_000067_referral_rls
Revises: 20261230_000066_paper_companion_access
Create Date: 2026-12-30

``referral_codes`` is owned by one tenant. A signup may look up one code by
exact value, so a narrow SELECT policy allows that lookup through the
transaction-local ``app.referral_code`` setting. Writes still require the
owning tenant.

``referral_attributions`` links a referrer tenant and a referred tenant. A row
is visible to either side. The referred tenant creates, updates and deletes
the row; the referrer can only read it.

The migration is a no-op on SQLite, which has no row-level security.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261230_000067_referral_rls"
down_revision = "20261230_000066_paper_companion_access"
branch_labels = None
depends_on = None

TENANT = "current_setting('app.tenant_id', true)"
REFERRAL_CODE = "current_setting('app.referral_code', true)"


def _apply_rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in ("referral_codes", "referral_attributions"):
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))

    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "referral_codes"'))
    op.execute(
        sa.text(
            f'CREATE POLICY beacon_tenant_isolation ON "referral_codes" '
            f"USING (tenant_id = {TENANT}) "
            f"WITH CHECK (tenant_id = {TENANT})"
        )
    )
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_referral_code_lookup ON "referral_codes"'))
    op.execute(
        sa.text(
            f'CREATE POLICY beacon_referral_code_lookup ON "referral_codes" '
            f"FOR SELECT USING ("
            f"code = {REFERRAL_CODE} AND {REFERRAL_CODE} <> ''"
            f")"
        )
    )

    for name in (
        "beacon_referral_attribution_select",
        "beacon_referral_attribution_insert",
        "beacon_referral_attribution_update",
        "beacon_referral_attribution_delete",
    ):
        op.execute(sa.text(f'DROP POLICY IF EXISTS {name} ON "referral_attributions"'))

    both_sides = (
        f"referrer_tenant_id = {TENANT} OR referred_tenant_id = {TENANT}"
    )
    op.execute(
        sa.text(
            'CREATE POLICY beacon_referral_attribution_select ON "referral_attributions" '
            f"FOR SELECT USING ({both_sides})"
        )
    )
    op.execute(
        sa.text(
            'CREATE POLICY beacon_referral_attribution_insert ON "referral_attributions" '
            f"FOR INSERT WITH CHECK (referred_tenant_id = {TENANT})"
        )
    )
    referred_only = f"referred_tenant_id = {TENANT}"
    op.execute(
        sa.text(
            'CREATE POLICY beacon_referral_attribution_update ON "referral_attributions" '
            f"FOR UPDATE USING ({referred_only}) WITH CHECK ({referred_only})"
        )
    )
    op.execute(
        sa.text(
            'CREATE POLICY beacon_referral_attribution_delete ON "referral_attributions" '
            f"FOR DELETE USING ({referred_only})"
        )
    )


def upgrade() -> None:
    _apply_rls()


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(sa.text('DROP POLICY IF EXISTS beacon_tenant_isolation ON "referral_codes"'))
    op.execute(sa.text('DROP POLICY IF EXISTS beacon_referral_code_lookup ON "referral_codes"'))
    for name in (
        "beacon_referral_attribution_select",
        "beacon_referral_attribution_insert",
        "beacon_referral_attribution_update",
        "beacon_referral_attribution_delete",
    ):
        op.execute(sa.text(f'DROP POLICY IF EXISTS {name} ON "referral_attributions"'))

    for table in ("referral_codes", "referral_attributions"):
        op.execute(sa.text(f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY'))
