from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text as sql_text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="PERSONAL", index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), index=True)


class TenantMembership(Base):
    __tablename__ = "tenant_memberships"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_tenant_membership_tenant_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id"), index=True)
    role: Mapped[str] = mapped_column(String(24), default="OWNER", index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class TenantAuditEvent(Base):
    __tablename__ = "tenant_audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True, index=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("mobile_sessions.id"), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    resource_type: Mapped[str] = mapped_column(String(80), index=True)
    resource_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result: Mapped[str] = mapped_column(String(20), index=True)
    request_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class Mt5WorkerLease(Base):
    __tablename__ = "mt5_worker_leases"
    __table_args__ = (UniqueConstraint("tenant_id", "profile_id", name="uq_mt5_worker_lease_tenant_profile"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("mt5_profiles.id"), index=True)
    worker_id: Mapped[str] = mapped_column(String(100), index=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=1)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TenantPrivacyRequest(Base):
    __tablename__ = "tenant_privacy_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    requested_by_user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id"), index=True)
    request_type: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    artifact_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class TenantEntitlement(Base):
    __tablename__ = "tenant_entitlements"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    plan_code: Mapped[str] = mapped_column(String(40), default="PAPER", index=True)
    max_profiles: Mapped[int] = mapped_column(Integer, default=3)
    max_active_workers: Mapped[int] = mapped_column(Integer, default=1)
    live_execution_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC))


class TenantRuntimeState(Base):
    __tablename__ = "tenant_runtime_state"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    active_profile_id: Mapped[int | None] = mapped_column(ForeignKey("mt5_profiles.id"), nullable=True, index=True)
    auto_trading_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    emergency_halt_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    selected_symbols_json: Mapped[str] = mapped_column(Text, default="[]")
    symbol_volumes_json: Mapped[str] = mapped_column(Text, default="{}")
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), index=True)


class TenantCommand(Base):
    __tablename__ = "tenant_commands"
    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_command_idempotency"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("app_users.id"), index=True)
    command_type: Mapped[str] = mapped_column(String(40), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="QUEUED", index=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class Trade(Base):
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    signal_symbol: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    execution_symbol: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    side: Mapped[str] = mapped_column(String(8), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    quote_amount: Mapped[float] = mapped_column(Float)
    rsi_value: Mapped[float] = mapped_column(Float)
    signal: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(20))
    exchange_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    broker_position_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intended_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    slippage_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    strategy_weights: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_before: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pnl_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reconciliation_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class Mt5Profile(Base):
    __tablename__ = "mt5_profiles"
    __table_args__ = (Index("uq_mt5_profiles_one_active_per_tenant", "tenant_id", unique=True, postgresql_where=sql_text("is_active"), sqlite_where=sql_text("is_active = 1")),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    owner_id: Mapped[str] = mapped_column(String(64), index=True, default="local")
    label: Mapped[str] = mapped_column(String(100), index=True)
    login: Mapped[int] = mapped_column(index=True)
    password_encrypted: Mapped[str] = mapped_column(Text)
    server: Mapped[str] = mapped_column(String(100), index=True)
    terminal_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    symbols_csv: Mapped[str] = mapped_column(Text, default="")
    volume_lots: Mapped[float] = mapped_column(Float, default=0.01)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    last_connection_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_connection_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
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


class AppUser(Base):
    __tablename__ = "app_users"
    __table_args__ = (UniqueConstraint("public_id", name="uq_app_users_public_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    public_id: Mapped[str] = mapped_column(String(36), index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class MobileSession(Base):
    __tablename__ = "mobile_sessions"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    device_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class AuthRateLimitEntry(Base):
    __tablename__ = "auth_rate_limit_entries"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    key: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class ExecutionRequest(Base):
    __tablename__ = "execution_requests"
    __table_args__ = (UniqueConstraint("account_scope", "idempotency_key", name="uq_execution_requests_account_scope_idempotency_key"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    account_scope: Mapped[str] = mapped_column(String(160), index=True, default="default")
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True)
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    signal_symbol: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(20), index=True)
    action: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BrokerFillJournal(Base):
    __tablename__ = "broker_fill_journal"
    __table_args__ = (
        UniqueConstraint("provider", "execution_symbol", "broker_fill_id", name="uq_fill_journal_entry"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    provider: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(20), index=True)
    broker_fill_id: Mapped[str] = mapped_column(String(128), index=True)
    side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_payload: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class BrokerPositionJournal(Base):
    __tablename__ = "broker_position_journal"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    provider: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(20), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    raw_payload: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class StrategyRegistry(Base):
    __tablename__ = "strategy_registry"

    strategy_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    supported_timeframes: Mapped[str] = mapped_column(Text, default="[]")
    suitable_regimes: Mapped[str] = mapped_column(Text, default="[]")
    lifecycle_stage: Mapped[str] = mapped_column(String(32), default="RESEARCH", index=True)
    enabled_for_signals: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), index=True
    )


class StrategyScorecard(Base):
    __tablename__ = "strategy_scorecards"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    strategy_id: Mapped[str] = mapped_column(ForeignKey("strategy_registry.strategy_id"), index=True)
    evaluation_stage: Mapped[str] = mapped_column(String(32), index=True)
    sample_size: Mapped[int] = mapped_column(Integer)
    total_return_pct: Mapped[float] = mapped_column(Float)
    expectancy: Mapped[float] = mapped_column(Float)
    sharpe_ratio: Mapped[float] = mapped_column(Float)
    sortino_ratio: Mapped[float] = mapped_column(Float)
    profit_factor: Mapped[float] = mapped_column(Float)
    win_rate_pct: Mapped[float] = mapped_column(Float)
    average_win: Mapped[float] = mapped_column(Float)
    average_loss: Mapped[float] = mapped_column(Float)
    max_drawdown_pct: Mapped[float] = mapped_column(Float)
    maximum_consecutive_losses: Mapped[int] = mapped_column(Integer)
    turnover: Mapped[float] = mapped_column(Float, default=0.0)
    transaction_costs: Mapped[float] = mapped_column(Float, default=0.0)
    correlation_to_portfolio: Mapped[float | None] = mapped_column(Float, nullable=True)
    marginal_sharpe_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    marginal_drawdown_delta_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    improves_portfolio: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class RiskControlState(Base):
    __tablename__ = "risk_control_state"

    scope: Mapped[str] = mapped_column(String(80), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    emergency_stop_enabled: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    reason: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(String(128))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class RiskControlEvent(Base):
    __tablename__ = "risk_control_events"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    scope: Mapped[str] = mapped_column(String(80), index=True)
    control_name: Mapped[str] = mapped_column(String(80), index=True)
    previous_enabled: Mapped[bool] = mapped_column(Boolean)
    enabled: Mapped[bool] = mapped_column(Boolean, index=True)
    reason: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class AccountRiskLedger(Base):
    __tablename__ = "account_risk_ledger"

    account_scope: Mapped[str] = mapped_column(String(160), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    current_day: Mapped[str] = mapped_column(String(10), index=True)
    current_week: Mapped[str] = mapped_column(String(10), index=True)
    day_start_equity: Mapped[float] = mapped_column(Float)
    week_start_equity: Mapped[float] = mapped_column(Float)
    high_water_equity: Mapped[float] = mapped_column(Float)
    current_equity: Mapped[float] = mapped_column(Float)
    consecutive_losses: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class StrategyTradeAttribution(Base):
    __tablename__ = "strategy_trade_attribution"
    __table_args__ = (UniqueConstraint("entry_trade_id", "strategy_id", name="uq_strategy_attribution_entry_strategy"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    entry_trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), index=True)
    exit_trade_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"), nullable=True, index=True)
    strategy_id: Mapped[str] = mapped_column(String(80), index=True)
    signal_action: Mapped[str] = mapped_column(String(8))
    raw_confidence: Mapped[float] = mapped_column(Float)
    allocation_weight: Mapped[float] = mapped_column(Float)
    calibrated_probability: Mapped[float] = mapped_column(Float)
    regime: Mapped[str] = mapped_column(String(40), index=True)
    timeframe: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="OPEN", index=True)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_return: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class ResearchExperiment(Base):
    __tablename__ = "research_experiments"
    __table_args__ = (UniqueConstraint("strategy_id", "artifact_hash", name="uq_research_strategy_artifact"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    strategy_id: Mapped[str] = mapped_column(ForeignKey("strategy_registry.strategy_id"), index=True)
    evaluation_stage: Mapped[str] = mapped_column(String(32), index=True)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    artifact_hash: Mapped[str] = mapped_column(String(64), index=True)
    artifact_json: Mapped[str] = mapped_column(Text)
    scorecard_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_scorecards.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class RiskDecisionRecord(Base):
    __tablename__ = "risk_decisions"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    account_scope: Mapped[str] = mapped_column(String(160), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(32), index=True)
    action: Mapped[str] = mapped_column(String(20), index=True)
    approved: Mapped[bool] = mapped_column(Boolean, index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rules_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class PositionManagementState(Base):
    __tablename__ = "position_management_state"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    entry_trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id"), unique=True, index=True)
    execution_symbol: Mapped[str] = mapped_column(String(32), index=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    entry_price: Mapped[float] = mapped_column(Float)
    initial_stop: Mapped[float] = mapped_column(Float)
    current_stop: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    initial_quantity: Mapped[float] = mapped_column(Float)
    remaining_quantity: Mapped[float] = mapped_column(Float)
    highest_price: Mapped[float] = mapped_column(Float)
    policy_json: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class OperationalEvent(Base):
    __tablename__ = "operational_events"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    category: Mapped[str] = mapped_column(String(80), index=True)
    severity: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    message: Mapped[str] = mapped_column(Text)
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    actor: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class DeploymentEvidence(Base):
    __tablename__ = "deployment_evidence"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    stage: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    evidence_hash: Mapped[str] = mapped_column(String(64), index=True)
    details_json: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class ExecutionCostObservation(Base):
    __tablename__ = "execution_cost_observations"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    provider: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(32), index=True)
    session_label: Mapped[str] = mapped_column(String(20), default="ALL", index=True)
    spread_bps: Mapped[float] = mapped_column(Float)
    slippage_bps: Mapped[float] = mapped_column(Float)
    fee_bps: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40), default="EXECUTION_TCA", index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class ExecutionCostProfile(Base):
    __tablename__ = "execution_cost_profiles"
    __table_args__ = (
        UniqueConstraint("provider", "execution_symbol", "session_label", name="uq_execution_cost_profile_scope"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    provider: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(32), index=True)
    session_label: Mapped[str] = mapped_column(String(20), default="ALL", index=True)
    sample_size: Mapped[int] = mapped_column(Integer)
    median_spread_bps: Mapped[float] = mapped_column(Float)
    median_slippage_bps: Mapped[float] = mapped_column(Float)
    median_fee_bps: Mapped[float] = mapped_column(Float)
    observed_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_to: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class AlertDelivery(Base):
    __tablename__ = "alert_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    event_id: Mapped[int | None] = mapped_column(ForeignKey("operational_events.id"), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(32), index=True)
    destination_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    payload_json: Mapped[str] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RestoreDrillRecord(Base):
    __tablename__ = "restore_drill_records"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    source_fingerprint: Mapped[str] = mapped_column(String(64))
    backup_fingerprint: Mapped[str] = mapped_column(String(64))
    source_tables: Mapped[int] = mapped_column(Integer)
    restored_tables: Mapped[int] = mapped_column(Integer)
    details_json: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


class SecretRotationRecord(Base):
    __tablename__ = "secret_rotation_records"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    secret_name: Mapped[str] = mapped_column(String(80), index=True)
    previous_fingerprint: Mapped[str] = mapped_column(String(64))
    new_fingerprint: Mapped[str] = mapped_column(String(64))
    evidence_reference: Mapped[str] = mapped_column(String(255))
    actor: Mapped[str] = mapped_column(String(128), index=True)
    rotated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
