"""Add tenant_id to execution_cost_profiles and execution_cost_observations

Revision ID: 20261202_000022_execution_cost_tenant
Revises: 20261202_000021_tenant_backfill_and_enforce
Create Date: 2026-12-09
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "20261202_000022_execution_cost_tenant"
down_revision = "20261202_000021_tenant_backfill_and_enforce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # 1. Add nullable tenant_id columns (expand phase)
    for table in ["execution_cost_profiles", "execution_cost_observations"]:
        if table in tables:
            columns = [c["name"] for c in inspector.get_columns(table)]
            if "tenant_id" not in columns:
                op.add_column(table, sa.Column("tenant_id", sa.String(36), nullable=True, index=True))

    # 2. Backfill tenant_id='local' for existing rows
    for table in ["execution_cost_profiles", "execution_cost_observations"]:
        if table in tables:
            bind.execute(sa.text(f"UPDATE {table} SET tenant_id = 'local' WHERE tenant_id IS NULL"))

    # 3. Update unique constraint on execution_cost_profiles
    if "execution_cost_profiles" in tables and bind.dialect.name != "sqlite":
        # Drop old constraint
        constraints = inspector.get_unique_constraints("execution_cost_profiles")
        old_constraint = next(
            (c["name"] for c in constraints if set(c.get("column_names", [])) == {"provider", "execution_symbol", "session_label"}),
            None
        )
        if old_constraint:
            op.drop_constraint(old_constraint, "execution_cost_profiles", type_="unique")
        # Add new constraint with tenant_id
        op.create_unique_constraint(
            "uq_execution_cost_profile_tenant_scope",
            "execution_cost_profiles",
            ["tenant_id", "provider", "execution_symbol", "session_label"]
        )

    # 4. Make tenant_id NOT NULL (enforce phase)
    for table in ["execution_cost_profiles", "execution_cost_observations"]:
        if table in tables:
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table(table) as batch_op:
                    batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=False)
            else:
                op.alter_column(table, "tenant_id", existing_type=sa.String(36), nullable=False)

    # 5. Add RLS policies for PostgreSQL
    if bind.dialect.name == "postgresql":
        for table in ["execution_cost_profiles", "execution_cost_observations"]:
            if table in tables:
                op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
                op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

        op.execute("""
            CREATE POLICY execution_cost_profiles_tenant_isolation ON execution_cost_profiles
            FOR ALL TO beacon_app
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """)

        op.execute("""
            CREATE POLICY execution_cost_observations_tenant_isolation ON execution_cost_observations
            FOR ALL TO beacon_app
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # Drop RLS policies (PostgreSQL only)
    if bind.dialect.name == "postgresql":
        for table in ["execution_cost_profiles", "execution_cost_observations"]:
            if table in tables:
                op.execute(f"DROP POLICY IF EXISTS {table}_tenant_isolation ON {table}")

    # Drop unique constraint with tenant_id
    if "execution_cost_profiles" in tables:
        op.drop_constraint("uq_execution_cost_profile_tenant_scope", "execution_cost_profiles", type_="unique")
        if bind.dialect.name != "sqlite":
            op.create_unique_constraint(
                "uq_execution_cost_profile_scope",
                "execution_cost_profiles",
                ["provider", "execution_symbol", "session_label"]
            )

    # Make tenant_id nullable again
    for table in ["execution_cost_profiles", "execution_cost_observations"]:
        if table in tables:
            columns = [c["name"] for c in inspector.get_columns(table)]
            if "tenant_id" in columns:
                if bind.dialect.name == "sqlite":
                    with op.batch_alter_table(table) as batch_op:
                        batch_op.alter_column("tenant_id", existing_type=sa.String(36), nullable=True)
                else:
                    op.alter_column(table, "tenant_id", existing_type=sa.String(36), nullable=True)

    # Note: We don't drop the column to preserve data