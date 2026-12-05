"""Add personal tenants, tenant-scoped records, worker leases, and SaaS controls."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision = "20261202_000017"
down_revision = "20261202_000016"
branch_labels = None
depends_on = None


PRIVATE_TABLES = (
    "trades",
    "mt5_profiles",
    "mt5_execution_jobs",
    "execution_requests",
    "broker_fill_journal",
    "broker_position_journal",
    "risk_control_state",
    "risk_control_events",
    "account_risk_ledger",
    "strategy_trade_attribution",
    "research_experiments",
    "risk_decisions",
    "position_management_state",
    "operational_events",
    "alert_deliveries",
    "tenant_audit_events",
    "mt5_worker_leases",
    "tenant_privacy_requests",
    "tenant_entitlements",
    "tenant_runtime_state",
    "tenant_commands",
)


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _add_tenant_column(table: str) -> None:
    if "tenant_id" in _columns(table):
        return
    with op.batch_alter_table(table) as batch:
        batch.add_column(sa.Column("tenant_id", sa.String(36), nullable=False, server_default="local"))
        batch.create_index(f"ix_{table}_tenant_id", ["tenant_id"])


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    now = datetime.now(UTC)

    if "tenants" not in tables:
        op.create_table(
            "tenants",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_tenants_kind", "tenants", ["kind"])
        op.create_index("ix_tenants_status", "tenants", ["status"])
        bind.execute(
            sa.text("INSERT INTO tenants (id, name, kind, status, created_at, updated_at) VALUES (:id, :name, 'PERSONAL', 'ACTIVE', :now, :now)"),
            {"id": "local", "name": "Legacy Local Tenant", "now": now},
        )

    if "app_users" in tables:
        columns = _columns("app_users")
        with op.batch_alter_table("app_users") as batch:
            if "public_id" not in columns:
                batch.add_column(sa.Column("public_id", sa.String(36), nullable=True))
            if "tenant_id" not in columns:
                batch.add_column(sa.Column("tenant_id", sa.String(36), nullable=True))
        users = list(bind.execute(sa.text("SELECT id, email FROM app_users")))
        for user_id, email in users:
            tenant_id = str(uuid4())
            public_id = str(uuid4())
            bind.execute(
                sa.text("INSERT INTO tenants (id, name, kind, status, created_at, updated_at) VALUES (:id, :name, 'PERSONAL', 'ACTIVE', :now, :now)"),
                {"id": tenant_id, "name": f"{email} personal tenant", "now": now},
            )
            bind.execute(
                sa.text("UPDATE app_users SET public_id=:public_id, tenant_id=:tenant_id WHERE id=:user_id"),
                {"public_id": public_id, "tenant_id": tenant_id, "user_id": user_id},
            )
            owner = bind.execute(sa.text("SELECT owner_id FROM app_users WHERE id=:id"), {"id": user_id}).scalar_one()
            for table in ("mt5_profiles", "mt5_execution_jobs"):
                if table in tables:
                    _add_tenant_column(table)
                    bind.execute(sa.text(f"UPDATE {table} SET tenant_id=:tenant_id WHERE owner_id=:owner"), {"tenant_id": tenant_id, "owner": owner})
        with op.batch_alter_table("app_users") as batch:
            batch.alter_column("public_id", nullable=False)
            batch.alter_column("tenant_id", nullable=False)
            batch.create_unique_constraint("uq_app_users_public_id", ["public_id"])
            batch.create_index("ix_app_users_public_id", ["public_id"])
            batch.create_index("ix_app_users_tenant_id", ["tenant_id"])

    for table in PRIVATE_TABLES:
        if table in tables:
            _add_tenant_column(table)

    if "mobile_sessions" in tables:
        columns = _columns("mobile_sessions")
        with op.batch_alter_table("mobile_sessions") as batch:
            if "user_id" not in columns:
                batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
                batch.create_index("ix_mobile_sessions_user_id", ["user_id"])
            if "tenant_id" not in columns:
                batch.add_column(sa.Column("tenant_id", sa.String(36), nullable=False, server_default="local"))
                batch.create_index("ix_mobile_sessions_tenant_id", ["tenant_id"])
        bind.execute(sa.text("UPDATE mobile_sessions SET user_id=(SELECT id FROM app_users WHERE app_users.owner_id=mobile_sessions.owner_id), tenant_id=COALESCE((SELECT tenant_id FROM app_users WHERE app_users.owner_id=mobile_sessions.owner_id), 'local')"))

    if "tenant_memberships" not in tables:
        op.create_table(
            "tenant_memberships",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
            sa.Column("role", sa.String(24), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_tenant_membership_tenant_user"),
        )
        op.create_index("ix_tenant_memberships_tenant_id", "tenant_memberships", ["tenant_id"])
        op.create_index("ix_tenant_memberships_user_id", "tenant_memberships", ["user_id"])
        bind.execute(sa.text("INSERT INTO tenant_memberships (tenant_id, user_id, role, status, created_at) SELECT tenant_id, id, 'OWNER', 'ACTIVE', :now FROM app_users"), {"now": now})

    if "tenant_audit_events" not in tables:
        op.create_table(
            "tenant_audit_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("mobile_sessions.id"), nullable=True),
            sa.Column("action", sa.String(80), nullable=False),
            sa.Column("resource_type", sa.String(80), nullable=False),
            sa.Column("resource_id", sa.String(80), nullable=True),
            sa.Column("result", sa.String(20), nullable=False),
            sa.Column("request_id", sa.String(80), nullable=True),
            sa.Column("details_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        for column in ("tenant_id", "actor_user_id", "session_id", "action", "resource_type", "result", "request_id", "created_at"):
            op.create_index(f"ix_tenant_audit_events_{column}", "tenant_audit_events", [column])

    if "mt5_worker_leases" not in tables:
        op.create_table(
            "mt5_worker_leases",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("profile_id", sa.Integer(), sa.ForeignKey("mt5_profiles.id"), nullable=False),
            sa.Column("worker_id", sa.String(100), nullable=False),
            sa.Column("fencing_token", sa.Integer(), nullable=False),
            sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("tenant_id", "profile_id", name="uq_mt5_worker_lease_tenant_profile"),
        )
        for column in ("tenant_id", "profile_id", "worker_id", "acquired_at", "heartbeat_at", "expires_at"):
            op.create_index(f"ix_mt5_worker_leases_{column}", "mt5_worker_leases", [column])

    if "tenant_privacy_requests" not in tables:
        op.create_table(
            "tenant_privacy_requests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("requested_by_user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
            sa.Column("request_type", sa.String(20), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("artifact_reference", sa.String(255), nullable=True),
            sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
        for column in ("tenant_id", "requested_by_user_id", "request_type", "status", "requested_at", "completed_at"):
            op.create_index(f"ix_tenant_privacy_requests_{column}", "tenant_privacy_requests", [column])

    if "tenant_entitlements" not in tables:
        op.create_table(
            "tenant_entitlements",
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), primary_key=True),
            sa.Column("plan_code", sa.String(40), nullable=False),
            sa.Column("max_profiles", sa.Integer(), nullable=False),
            sa.Column("max_active_workers", sa.Integer(), nullable=False),
            sa.Column("live_execution_allowed", sa.Boolean(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_tenant_entitlements_plan_code", "tenant_entitlements", ["plan_code"])
        bind.execute(sa.text("INSERT INTO tenant_entitlements (tenant_id, plan_code, max_profiles, max_active_workers, live_execution_allowed, updated_at) SELECT id, 'PAPER', 3, 1, false, :now FROM tenants"), {"now": now})

    if "tenant_runtime_state" not in tables:
        op.create_table(
            "tenant_runtime_state",
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), primary_key=True),
            sa.Column("active_profile_id", sa.Integer(), sa.ForeignKey("mt5_profiles.id"), nullable=True),
            sa.Column("auto_trading_enabled", sa.Boolean(), nullable=False),
            sa.Column("emergency_halt_enabled", sa.Boolean(), nullable=False),
            sa.Column("selected_symbols_json", sa.Text(), nullable=False),
            sa.Column("symbol_volumes_json", sa.Text(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_tenant_runtime_state_active_profile_id", "tenant_runtime_state", ["active_profile_id"])
        op.create_index("ix_tenant_runtime_state_updated_at", "tenant_runtime_state", ["updated_at"])
        bind.execute(sa.text("INSERT INTO tenant_runtime_state (tenant_id, active_profile_id, auto_trading_enabled, emergency_halt_enabled, selected_symbols_json, symbol_volumes_json, version, updated_at) SELECT id, NULL, false, false, '[]', '{}', 1, :now FROM tenants"), {"now": now})

    if "tenant_commands" not in tables:
        op.create_table(
            "tenant_commands",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False),
            sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("app_users.id"), nullable=False),
            sa.Column("command_type", sa.String(40), nullable=False),
            sa.Column("idempotency_key", sa.String(128), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("error", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_command_idempotency"),
        )
        for column in ("tenant_id", "actor_user_id", "command_type", "idempotency_key", "status", "created_at", "completed_at"):
            op.create_index(f"ix_tenant_commands_{column}", "tenant_commands", [column])

    # Normalize duplicate active profiles before enforcing one active account per tenant.
    if "mt5_profiles" in tables:
        active_rows = list(bind.execute(sa.text("SELECT tenant_id, id FROM mt5_profiles WHERE is_active = true ORDER BY tenant_id, updated_at DESC, id DESC")))
        seen: set[str] = set()
        for tenant_id, profile_id in active_rows:
            if tenant_id in seen:
                bind.execute(sa.text("UPDATE mt5_profiles SET is_active=false WHERE id=:id"), {"id": profile_id})
            else:
                seen.add(tenant_id)
        op.create_index("uq_mt5_profiles_one_active_per_tenant", "mt5_profiles", ["tenant_id"], unique=True, postgresql_where=sa.text("is_active"), sqlite_where=sa.text("is_active = 1"))

    if bind.dialect.name == "postgresql":
        tables = set(sa.inspect(bind).get_table_names())
        for table in PRIVATE_TABLES:
            if table not in tables:
                continue
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
            op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{table}"'))
            op.execute(sa.text(f'''CREATE POLICY beacon_tenant_isolation ON "{table}" USING (tenant_id = current_setting('app.tenant_id', true)) WITH CHECK (tenant_id = current_setting('app.tenant_id', true))'''))


def downgrade() -> None:
    # Tenant migrations are intentionally expand-only. Destructive rollback would
    # risk merging records from different customers and is therefore prohibited.
    raise RuntimeError("SaaS tenancy migration is irreversible; restore the verified pre-migration backup instead.")
