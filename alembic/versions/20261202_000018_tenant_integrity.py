"""Verify tenant ownership and add production tenant foreign keys."""

from alembic import op
import sqlalchemy as sa


revision = "20261202_000018"
down_revision = "20261202_000017"
branch_labels = None
depends_on = None


PRIVATE_TABLES = (
    "trades", "mt5_profiles", "mt5_execution_jobs", "execution_requests",
    "broker_fill_journal", "broker_position_journal", "risk_control_state",
    "risk_control_events", "account_risk_ledger", "strategy_trade_attribution",
    "research_experiments", "risk_decisions", "position_management_state",
    "operational_events", "alert_deliveries",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    for table in PRIVATE_TABLES:
        if table not in tables:
            continue
        orphan = bind.execute(sa.text(f'SELECT COUNT(*) FROM "{table}" p LEFT JOIN tenants t ON t.id=p.tenant_id WHERE p.tenant_id IS NULL OR t.id IS NULL')).scalar_one()
        if orphan:
            raise RuntimeError(f"Tenant-integrity migration blocked: {table} contains {orphan} orphan rows.")

    if bind.dialect.name != "postgresql":
        return

    for table in PRIVATE_TABLES:
        if table not in tables:
            continue
        foreign_keys = sa.inspect(bind).get_foreign_keys(table)
        has_tenant_fk = any(item.get("constrained_columns") == ["tenant_id"] and item.get("referred_table") == "tenants" for item in foreign_keys)
        if not has_tenant_fk:
            op.create_foreign_key(f"fk_{table}_tenant_id", table, "tenants", ["tenant_id"], ["id"], ondelete="RESTRICT")

    mobile_fks = sa.inspect(bind).get_foreign_keys("mobile_sessions")
    if not any(item.get("constrained_columns") == ["user_id"] for item in mobile_fks):
        op.create_foreign_key("fk_mobile_sessions_user_id", "mobile_sessions", "app_users", ["user_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    raise RuntimeError("Tenant integrity constraints are irreversible; restore the verified backup instead.")
