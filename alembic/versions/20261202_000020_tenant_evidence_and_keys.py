"""Add tenant_id to evidence tables, reserved platform tenant, research uniqueness, RLS policies

Revision ID: 20261202_000020_tenant_evidence_and_keys
Revises: 20261202_000019_worker_fencing
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "20261202_000020_tenant_evidence_and_keys"
down_revision = "20261202_000019_worker_fencing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Alembic creates alembic_version.version_num as VARCHAR(32), but this
    # revision and the next two have longer identifiers. Widen it before this
    # revision is recorded, otherwise PostgreSQL raises StringDataRightTruncation
    # after the migration body has already run.
    if bind.dialect.name == "postgresql" and "alembic_version" in tables:
        op.alter_column(
            "alembic_version",
            "version_num",
            existing_type=sa.String(32),
            type_=sa.String(255),
            existing_nullable=False,
        )

    # 1. Add nullable tenant_id columns to evidence tables (expand phase)
    evidence_tables = [
        ("deployment_evidence", "tenant_id"),
        ("restore_drill_records", "tenant_id"),
        ("secret_rotation_records", "tenant_id"),
    ]

    for table, column in evidence_tables:
        if table in tables:
            # Check if column already exists
            columns = [c["name"] for c in inspector.get_columns(table)]
            if column not in columns:
                op.add_column(table, sa.Column("tenant_id", sa.String(36), nullable=True, index=True))

    # 2. Add reserved 'platform' tenant row
    if "tenants" in tables:
        # Check if platform tenant already exists
        result = bind.execute(sa.text("SELECT 1 FROM tenants WHERE id = 'platform'")).fetchone()
        if not result:
            # Use dialect-appropriate datetime
            if bind.dialect.name == "postgresql":
                bind.execute(sa.text(
                    "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                    "VALUES ('platform', 'Platform Operations', 'PLATFORM', 'ACTIVE', NOW(), NOW())"
                ))
            else:
                # SQLite
                bind.execute(sa.text(
                    "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                    "VALUES ('platform', 'Platform Operations', 'PLATFORM', 'ACTIVE', datetime('now'), datetime('now'))"
                ))

    # 3. Add unique constraint (tenant_id, strategy_id, artifact_hash) on research_experiments
    if "research_experiments" in tables:
        # Check if constraint already exists
        constraints = inspector.get_unique_constraints("research_experiments")
        has_tenant_constraint = any(
            set(c.get("column_names", [])) == {"tenant_id", "strategy_id", "artifact_hash"}
            for c in constraints
        )
        if not has_tenant_constraint:
            # Drop old constraint if it exists (will be dropped in contract phase)
            old_constraint = next(
                (c["name"] for c in constraints if set(c.get("column_names", [])) == {"strategy_id", "artifact_hash"}),
                None
            )
            if old_constraint:
                if bind.dialect.name == "sqlite":
                    with op.batch_alter_table("research_experiments") as batch_op:
                        batch_op.drop_constraint(old_constraint, type_="unique")
                else:
                    op.drop_constraint(old_constraint, "research_experiments", type_="unique")
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("research_experiments") as batch_op:
                    batch_op.create_unique_constraint(
                        "uq_research_tenant_strategy_artifact",
                        ["tenant_id", "strategy_id", "artifact_hash"]
                    )
            else:
                op.create_unique_constraint(
                    "uq_research_tenant_strategy_artifact",
                    "research_experiments",
                    ["tenant_id", "strategy_id", "artifact_hash"]
                )

    # 4. Add RLS policies for evidence tables (PostgreSQL only)
    if bind.dialect.name == "postgresql":
        # Enable RLS on evidence tables
        for table in ["deployment_evidence", "restore_drill_records", "secret_rotation_records"]:
            if table in tables:
                op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
                op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

        # Policy: tenant sees only their own evidence
        op.execute("""
            CREATE POLICY deployment_evidence_tenant_isolation ON deployment_evidence
            FOR ALL TO beacon_app
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """)

        op.execute("""
            CREATE POLICY restore_drill_records_tenant_isolation ON restore_drill_records
            FOR ALL TO beacon_app
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """)

        op.execute("""
            CREATE POLICY secret_rotation_records_tenant_isolation ON secret_rotation_records
            FOR ALL TO beacon_app
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """)

        # Platform tenant can see platform evidence (exact tenant_id match)
        op.execute("""
            CREATE POLICY deployment_evidence_platform_access ON deployment_evidence
            FOR SELECT TO beacon_app
            USING (tenant_id = 'platform' AND current_setting('app.tenant_id', true) = 'platform')
        """)

        op.execute("""
            CREATE POLICY restore_drill_records_platform_access ON restore_drill_records
            FOR SELECT TO beacon_app
            USING (tenant_id = 'platform' AND current_setting('app.tenant_id', true) = 'platform')
        """)

        op.execute("""
            CREATE POLICY secret_rotation_records_platform_access ON secret_rotation_records
            FOR SELECT TO beacon_app
            USING (tenant_id = 'platform' AND current_setting('app.tenant_id', true) = 'platform')
        """)

        # Also add RLS policies for existing tables that may be missing them
        existing_tenant_tables = [
            "deployment_evidence", "restore_drill_records", "secret_rotation_records",
            "account_risk_ledger", "risk_control_state", "risk_control_events",
            "strategy_trade_attribution", "research_experiments", "execution_cost_profiles"
        ]
        for table in existing_tenant_tables:
            if table in tables:
                # Check if RLS is already enabled
                rls_result = bind.execute(sa.text(f"SELECT relrowsecurity FROM pg_class WHERE relname = '{table}'")).fetchone()
                if rls_result and not rls_result[0]:
                    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
                    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Drop RLS policies (PostgreSQL only)
    if bind.dialect.name == "postgresql":
        for table in ["deployment_evidence", "restore_drill_records", "secret_rotation_records"]:
            if table in tables:
                op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table}")
                op.execute(f"DROP POLICY IF EXISTS {table}_platform_access ON {table}")

    # Drop the tenant-qualified unique constraint on research_experiments and
    # restore the legacy constraint. SQLite requires batch mode here too.
    if "research_experiments" in tables:
        constraints = sa.inspect(bind).get_unique_constraints("research_experiments")
        has_tenant_constraint = any(
            c.get("name") == "uq_research_tenant_strategy_artifact"
            or set(c.get("column_names", [])) == {"tenant_id", "strategy_id", "artifact_hash"}
            for c in constraints
        )
        has_legacy_constraint = any(
            c.get("name") == "uq_research_strategy_artifact"
            or set(c.get("column_names", [])) == {"strategy_id", "artifact_hash"}
            for c in constraints
        )
        if has_tenant_constraint:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("research_experiments") as batch_op:
                    batch_op.drop_constraint("uq_research_tenant_strategy_artifact", type_="unique")
                    if not has_legacy_constraint:
                        batch_op.create_unique_constraint(
                            "uq_research_strategy_artifact",
                            ["strategy_id", "artifact_hash"]
                        )
            else:
                op.drop_constraint("uq_research_tenant_strategy_artifact", "research_experiments", type_="unique")
                if not has_legacy_constraint:
                    op.create_unique_constraint(
                        "uq_research_strategy_artifact",
                        "research_experiments",
                        ["strategy_id", "artifact_hash"]
                    )

    # Remove tenant_id columns from evidence tables
    for table, column in [("deployment_evidence", "tenant_id"), ("restore_drill_records", "tenant_id"), ("secret_rotation_records", "tenant_id")]:
        if table in tables:
            columns = [c["name"] for c in inspector.get_columns(table)]
            if column in columns:
                if bind.dialect.name == "sqlite":
                    # SQLite batch mode reflects and recreates indexes; an
                    # index that still references the dropped column fails the
                    # table rebuild, so drop those indexes first.
                    indexed = [
                        item["name"]
                        for item in inspector.get_indexes(table)
                        if item.get("column_names") == [column] and item.get("name")
                    ]
                    with op.batch_alter_table(table) as batch_op:
                        for index_name in indexed:
                            batch_op.drop_index(index_name)
                        batch_op.drop_column(column)
                else:
                    op.drop_column(table, column)

    # Note: We don't delete the platform tenant row as it may be referenced