"""Backfill tenant_id for evidence tables, rewrite legacy scope keys, verify constraints

Revision ID: 20261202_000021_tenant_backfill_and_enforce
Revises: 20261202_000020_tenant_evidence_and_keys
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "20261202_000021_tenant_backfill_and_enforce"
down_revision = "20261202_000020_tenant_evidence_and_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # 1. Backfill tenant_id='local' for existing local rows in evidence tables
    for table in ["deployment_evidence", "restore_drill_records", "secret_rotation_records"]:
        if table in tables:
            # Check if tenant_id column exists
            columns = [c["name"] for c in inspector.get_columns(table)]
            if "tenant_id" in columns:
                bind.execute(sa.text(f"UPDATE {table} SET tenant_id = 'local' WHERE tenant_id IS NULL"))

    # 2. Backfill the owning tenant before rewriting legacy scope keys.
    # A legacy 'global' halt belonged to the reserved local tenant; only an
    # explicitly platform-scoped row belongs to the platform tenant. Setting
    # both to 'platform' here mis-tags legacy local rows.
    if "risk_control_state" in tables:
        bind.execute(sa.text("UPDATE risk_control_state SET tenant_id = 'local' WHERE scope = 'global'"))
        bind.execute(sa.text("UPDATE risk_control_state SET tenant_id = 'platform' WHERE scope = 'platform'"))

    if "risk_control_events" in tables:
        bind.execute(sa.text("UPDATE risk_control_events SET tenant_id = 'local' WHERE scope = 'global'"))
        bind.execute(sa.text("UPDATE risk_control_events SET tenant_id = 'platform' WHERE scope = 'platform'"))

    # 3. Rewrite legacy scope keys to tenant-qualified form
    # risk_control_state: 'global' -> 'tenant:local:emergency_entry_halt', 'platform' -> 'platform:emergency_entry_halt'
    if "risk_control_state" in tables:
        bind.execute(sa.text(
            "UPDATE risk_control_state SET scope = 'tenant:local:emergency_entry_halt' "
            "WHERE scope = 'global'"
        ))
        bind.execute(sa.text(
            "UPDATE risk_control_state SET scope = 'platform:emergency_entry_halt' "
            "WHERE scope = 'platform'"
        ))
    
    if "risk_control_events" in tables:
        bind.execute(sa.text(
            "UPDATE risk_control_events SET scope = 'tenant:local:emergency_entry_halt' "
            "WHERE scope = 'global'"
        ))
        bind.execute(sa.text(
            "UPDATE risk_control_events SET scope = 'platform:emergency_entry_halt' "
            "WHERE scope = 'platform'"
        ))

    # 4. Rewrite account_risk_ledger account_scope to tenant-qualified form
    if "account_risk_ledger" in tables:
        bind.execute(sa.text(
            "UPDATE account_risk_ledger SET account_scope = tenant_id || ':' || account_scope "
            "WHERE account_scope NOT LIKE '%:%'"
        ))

    # 5. Verify no orphan rows in evidence tables
    for table in ["deployment_evidence", "restore_drill_records", "secret_rotation_records"]:
        if table in tables:
            orphan_count = bind.execute(sa.text(
                f"SELECT COUNT(*) FROM {table} e "
                f"LEFT JOIN tenants t ON t.id = e.tenant_id "
                f"WHERE e.tenant_id IS NULL OR t.id IS NULL"
            )).scalar()
            if orphan_count and orphan_count > 0:
                raise RuntimeError(f"Tenant backfill blocked: {table} contains {orphan_count} orphan rows.")

    # 6. Verify no orphan rows in risk tables
    for table in ["risk_control_state", "risk_control_events", "account_risk_ledger"]:
        if table in tables:
            orphan_count = bind.execute(sa.text(
                f"SELECT COUNT(*) FROM {table} e "
                f"LEFT JOIN tenants t ON t.id = e.tenant_id "
                f"WHERE e.tenant_id IS NULL OR t.id IS NULL"
            )).scalar()
            if orphan_count and orphan_count > 0:
                raise RuntimeError(f"Tenant backfill blocked: {table} contains {orphan_count} orphan rows.")

    # 7. Verify platform tenant has no memberships/entitlements
    if "tenant_memberships" in tables:
        platform_memberships = bind.execute(sa.text(
            "SELECT COUNT(*) FROM tenant_memberships WHERE tenant_id = 'platform'"
        )).scalar()
        if platform_memberships and platform_memberships > 0:
            raise RuntimeError("Platform tenant must not have memberships.")

    if "tenant_entitlements" in tables:
        platform_entitlements = bind.execute(sa.text(
            "SELECT COUNT(*) FROM tenant_entitlements WHERE tenant_id = 'platform'"
        )).scalar()
        if platform_entitlements and platform_entitlements > 0:
            raise RuntimeError("Platform tenant must not have entitlements.")

    # 8. Validate new unique constraint on research_experiments
    if "research_experiments" in tables:
        duplicates = bind.execute(sa.text(
            "SELECT tenant_id, strategy_id, artifact_hash, COUNT(*) as cnt "
            "FROM research_experiments "
            "GROUP BY tenant_id, strategy_id, artifact_hash "
            "HAVING COUNT(*) > 1"
        )).fetchall()
        if duplicates:
            raise RuntimeError(f"Duplicate research_experiments found: {duplicates}")

    # 9. Make tenant_id NOT NULL on evidence tables (enforce phase)
    # Using batch operations for SQLite compatibility
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("deployment_evidence") as batch_op:
            batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=False)
        with op.batch_alter_table("restore_drill_records") as batch_op:
            batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=False)
        with op.batch_alter_table("secret_rotation_records") as batch_op:
            batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=False)
    else:
        op.alter_column("deployment_evidence", "tenant_id", existing_type=sa.String(36), nullable=False)
        op.alter_column("restore_drill_records", "tenant_id", existing_type=sa.String(36), nullable=False)
        op.alter_column("secret_rotation_records", "tenant_id", existing_type=sa.String(36), nullable=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Note: We cannot fully reverse the scope rewrites without data loss
    # This is a best-effort downgrade for development only

    # Make tenant_id nullable again
    for table in ["deployment_evidence", "restore_drill_records", "secret_rotation_records"]:
        if table in tables:
            columns = [c["name"] for c in inspector.get_columns(table)]
            if "tenant_id" in columns:
                if bind.dialect.name == "sqlite":
                    with op.batch_alter_table(table) as batch_op:
                        batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=True)
                else:
                    op.alter_column(table, "tenant_id", existing_type=sa.String(36), nullable=True)

    # Revert scope keys (best effort)
    if "risk_control_state" in tables:
        bind.execute(sa.text("UPDATE risk_control_state SET scope = 'global' WHERE scope = 'tenant:local:emergency_entry_halt'"))
        bind.execute(sa.text("UPDATE risk_control_state SET scope = 'platform' WHERE scope = 'platform:emergency_entry_halt'"))

    if "risk_control_events" in tables:
        bind.execute(sa.text("UPDATE risk_control_events SET scope = 'global' WHERE scope = 'tenant:local:emergency_entry_halt'"))
        bind.execute(sa.text("UPDATE risk_control_events SET scope = 'platform' WHERE scope = 'platform:emergency_entry_halt'"))

    if "account_risk_ledger" in tables:
        # SQLite has no SUBSTRING(... FROM ...) / POSITION(... IN ...); use
        # substr/instr there and keep the SQL-standard form for PostgreSQL.
        if bind.dialect.name == "sqlite":
            bind.execute(sa.text(
                "UPDATE account_risk_ledger SET account_scope = substr(account_scope, instr(account_scope, ':') + 1) "
                "WHERE account_scope LIKE '%:%'"
            ))
        else:
            bind.execute(sa.text(
                "UPDATE account_risk_ledger SET account_scope = SUBSTRING(account_scope FROM POSITION(':' IN account_scope) + 1) "
                "WHERE account_scope LIKE '%:%'"
            ))

    # The research_experiments unique constraint is owned by migration 20:
    # this revision only validates it. Migration 20's downgrade restores it.