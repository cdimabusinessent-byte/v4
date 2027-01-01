"""Add tenant-level risk defaults for advanced traders.

Revision ID: 20270103_000084_tenant_risk_defaults
Revises: 20270102_000083_advanced_trader_risk_overrides
Create Date: 2027-01-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270103_000084_tenant_risk_defaults"
down_revision = "20270102_000083_advanced_trader_risk_overrides"
branch_labels = None
depends_on = None

TABLE = "tenant_risk_defaults"
TENANT = "current_setting('app.tenant_id', true)"


def _rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text(f'ALTER TABLE "{TABLE}" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text(f'ALTER TABLE "{TABLE}" FORCE ROW LEVEL SECURITY'))
    op.execute(sa.text(f'DROP POLICY IF EXISTS beacon_tenant_isolation ON "{TABLE}"'))
    op.execute(
        sa.text(
            f'CREATE POLICY beacon_tenant_isolation ON "{TABLE}" '
            f"USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})"
        )
    )


def upgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        _rls()
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("risk_daily_loss_limit_pct", sa.Float(), nullable=True),
        sa.Column("risk_daily_loss_kill_switch_pct", sa.Float(), nullable=True),
        sa.Column("risk_weekly_loss_limit_pct", sa.Float(), nullable=True),
        sa.Column("risk_total_drawdown_limit_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_consecutive_losses", sa.Integer(), nullable=True),
        sa.Column("risk_correlation_cap", sa.Float(), nullable=True),
        sa.Column("risk_portfolio_var_limit_pct", sa.Float(), nullable=True),
        sa.Column("risk_portfolio_es_limit_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_marginal_var_increase_pct", sa.Float(), nullable=True),
        sa.Column("risk_mt5_per_trade_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_per_trade_pct", sa.Float(), nullable=True),
        sa.Column("risk_mt5_max_active_positions", sa.Integer(), nullable=True),
        sa.Column("risk_min_seconds_between_trades", sa.Integer(), nullable=True),
        sa.Column("risk_max_quote_exposure_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_loss_per_trade_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_position_size_quote", sa.Float(), nullable=True),
        sa.Column("risk_max_portfolio_exposure_quote", sa.Float(), nullable=True),
        sa.Column("risk_max_concurrent_positions", sa.Integer(), nullable=True),
        sa.Column("risk_max_spread_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_slippage_pct", sa.Float(), nullable=True),
        sa.Column("risk_max_spread_pips", sa.Float(), nullable=True),
        sa.Column("exit_plan_json", sa.Text(), nullable=True),
        sa.Column("symbol_volume_json", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_risk_defaults_tenant"),
    )
    op.create_index("ix_tenant_risk_defaults_tenant_id", TABLE, ["tenant_id"])
    _rls()


def downgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(TABLE)