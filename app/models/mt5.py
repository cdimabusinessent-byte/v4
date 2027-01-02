from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text as sql_text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class Mt5Profile(Base):
    __tablename__ = "mt5_profiles"
    __table_args__ = (
        Index(
            "uq_mt5_profiles_one_active_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=sql_text("is_active"),
            sqlite_where=sql_text("is_active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    owner_id: Mapped[str] = mapped_column(String(64), index=True, default="local")
    label: Mapped[str] = mapped_column(String(100), index=True)
    login: Mapped[int] = mapped_column(index=True)
    password_encrypted: Mapped[str] = mapped_column(Text)
    server: Mapped[str] = mapped_column(String(100), index=True)
    terminal_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    worker_host_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_config_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_configs.id"), nullable=True, index=True)
    signal_engine_key: Mapped[str] = mapped_column(String(32), default="v2")
    strategy_execution_mode: Mapped[str] = mapped_column(String(16), default="all")
    single_strategy_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_single_strategy_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_signal_engine_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    previous_strategy_execution_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    symbols_csv: Mapped[str] = mapped_column(Text, default="")
    volume_lots: Mapped[float] = mapped_column(Float, default=0.01)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_connection_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_connection_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Proven by a successful terminal login only (TODO item 18). MT5 reports
    # the account kind as one number: 0 demo, 1 contest, 2 real.
    verified_trade_mode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    verified_login: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    verified_server: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # MT5 terminal_info().trade_allowed, the AutoTrading button state.
    # None means unknown: not checked yet, or the terminal did not answer.
    algo_trading_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class Mt5ProfileRiskOverride(Base):
    """Per-profile risk and control overrides for an advanced (paid) trader.

    Every field is nullable: ``NULL`` means inherit the platform default from
    ``Settings``. Stored values are validated by ``RiskOverrideService``
    (Phase 2). The base ``Settings`` object is never mutated.
    """

    __tablename__ = "mt5_profile_risk_overrides"
    __table_args__ = (
        UniqueConstraint("profile_id", name="uq_mt5_profile_risk_overrides_profile"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    profile_id: Mapped[int] = mapped_column(ForeignKey("mt5_profiles.id", ondelete="CASCADE"), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    # Risk limits (all nullable = inherit platform default)
    risk_daily_loss_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_daily_loss_kill_switch_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_weekly_loss_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_total_drawdown_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_consecutive_losses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_correlation_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_portfolio_var_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_portfolio_es_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_marginal_var_increase_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_mt5_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_mt5_max_active_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_min_seconds_between_trades: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_max_quote_exposure_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_loss_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_position_size_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_portfolio_exposure_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_concurrent_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_max_spread_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_slippage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_spread_pips: Mapped[float | None] = mapped_column(Float, nullable=True)

    exit_plan_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol_volume_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    auto_trading_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    session_filter_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class TenantRiskDefault(Base):
    """Tenant-level risk defaults for an advanced (paid) trader.

    Used when a profile has no override row. Every field is nullable:
    ``NULL`` means inherit the platform default from ``Settings``.
    """

    __tablename__ = "tenant_risk_defaults"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_tenant_risk_defaults_tenant"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)

    risk_daily_loss_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_daily_loss_kill_switch_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_weekly_loss_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_total_drawdown_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_consecutive_losses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_correlation_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_portfolio_var_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_portfolio_es_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_marginal_var_increase_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_mt5_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_mt5_max_active_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_min_seconds_between_trades: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_max_quote_exposure_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_loss_per_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_position_size_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_portfolio_exposure_quote: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_concurrent_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    risk_max_spread_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_slippage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_max_spread_pips: Mapped[float | None] = mapped_column(Float, nullable=True)

    exit_plan_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol_volume_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    auto_trading_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    session_filter_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class Mt5ExecutionJob(Base):
    __tablename__ = "mt5_execution_jobs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    owner_id: Mapped[str] = mapped_column(String(64), index=True, default="local")
    profile_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    execution_request_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    signal_symbol: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    execution_symbol: Mapped[str] = mapped_column(String(20), index=True)
    action: Mapped[str] = mapped_column(String(20), index=True)
    volume: Mapped[float] = mapped_column(Float)
    position_ticket: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    management_state_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    management_expected_version: Mapped[int | None] = mapped_column(nullable=True)
    management_action: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="QUEUED", index=True)
    result_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )
    # Worker fencing columns (migration 000019)
    claimed_by_worker_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    lease_fencing_token: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Mt5WorkerLease(Base):
    __tablename__ = "mt5_worker_leases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "profile_id", name="uq_mt5_worker_lease_tenant_profile"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("mt5_profiles.id"), index=True)
    worker_id: Mapped[str] = mapped_column(String(100), index=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=1)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)