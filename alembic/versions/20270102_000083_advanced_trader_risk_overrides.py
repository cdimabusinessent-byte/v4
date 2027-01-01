"""Add per-profile risk overrides for advanced traders.

Revision ID: 20270102_000083_advanced_trader_risk_overrides
Revises: 20270101_000082_user_live_scorecards
Create Date: 2027-01-02

What this migration does (docs/ADVANCED_TRADER_CUSTOMIZATION_PLAN.md, Phase 1):

* creates ``mt5_profile_risk_overrides`` with one row per MT5 profile;
* stores nullable risk, exit-plan, and symbol-volume overrides;
* enables and forces PostgreSQL RLS with the standard tenant policy.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270102_000083_advanced_trader_risk_overrides"
down_revision = "20270101_000082_user_live_scorecards"
branch_labels = None
depends_on = None

TABLE = "mt5_profile_risk_overrides"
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
        sa.Column("profile_id", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(["profile_id"], ["mt5_profiles.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("profile_id", name="uq_mt5_profile_risk_overrides_profile"),
    )
    op.create_index("ix_mt5_profile_risk_overrides_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_mt5_profile_risk_overrides_profile_id", TABLE, ["profile_id"])
    _rls()


def downgrade() -> None:
    if TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(TABLE)
