"""Repair legacy halt rows mis-tagged as the platform tenant

Revision ID: 20261202_000023
Revises: 20261202_000022_execution_cost_tenant
Create Date: 2026-12-11

Migration 21 originally stamped every legacy ``scope='global'`` halt row with
``tenant_id='platform'`` before rewriting the scope to the local tenant key.
Fresh installs are fixed in 21 itself, but databases that already ran the old
revision need a one-way data repair.
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "20261202_000023"
down_revision = "20261202_000022_execution_cost_tenant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "risk_control_state" in tables:
        bind.execute(sa.text(
            "UPDATE risk_control_state SET tenant_id = 'local' "
            "WHERE scope = 'tenant:local:emergency_entry_halt' AND tenant_id = 'platform'"
        ))
        bind.execute(sa.text(
            "UPDATE risk_control_state SET tenant_id = 'platform' "
            "WHERE scope = 'platform:emergency_entry_halt' AND tenant_id <> 'platform'"
        ))

    if "risk_control_events" in tables:
        bind.execute(sa.text(
            "UPDATE risk_control_events SET tenant_id = 'local' "
            "WHERE scope = 'tenant:local:emergency_entry_halt' AND tenant_id = 'platform'"
        ))
        bind.execute(sa.text(
            "UPDATE risk_control_events SET tenant_id = 'platform' "
            "WHERE scope = 'platform:emergency_entry_halt' AND tenant_id <> 'platform'"
        ))

    # Databases that ran the original SQLite upgrade of migration 22 kept the
    # legacy (provider, symbol, session) uniqueness because that revision
    # skipped the constraint swap on SQLite. Replace it now so two tenants can
    # store the same market/session profile. Fresh databases already have the
    # tenant-qualified constraint and are left untouched.
    if "execution_cost_profiles" in tables:
        constraints = sa.inspect(bind).get_unique_constraints("execution_cost_profiles")
        legacy = next(
            (
                item["name"]
                for item in constraints
                if item.get("name")
                and set(item.get("column_names", []))
                == {"provider", "execution_symbol", "session_label"}
            ),
            None,
        )
        has_tenant_constraint = any(
            set(item.get("column_names", []))
            == {"tenant_id", "provider", "execution_symbol", "session_label"}
            for item in constraints
        )
        if legacy and not has_tenant_constraint:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("execution_cost_profiles") as batch_op:
                    batch_op.drop_constraint(legacy, type_="unique")
                    batch_op.create_unique_constraint(
                        "uq_execution_cost_profile_tenant_scope",
                        ["tenant_id", "provider", "execution_symbol", "session_label"],
                    )
            else:
                op.drop_constraint(legacy, "execution_cost_profiles", type_="unique")
                op.create_unique_constraint(
                    "uq_execution_cost_profile_tenant_scope",
                    "execution_cost_profiles",
                    ["tenant_id", "provider", "execution_symbol", "session_label"],
                )


def downgrade() -> None:
    # Deliberately one-way: reverting this repair would reintroduce the
    # cross-tenant mis-tag. The scope keys are already tenant-qualified.
    pass
