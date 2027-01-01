from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class StrategyConfig(Base):
    """One strategy setup for one tenant.

    Three tracks share this table (see TODO_2026-12-15.md, item 14 and item 21):

    * ``beacon_default`` - Beacon's own strategy set. One active row per tenant.
      It is the only config that can trade live by default, and the user
      cannot edit it.
    * ``user_paper`` - a strategy config made by the user. It holds exactly
      one catalog strategy. Many may be saved, but only one is active per
      tenant at a time. It runs in the paper ledger only and never sends an
      order to a broker.
    * ``user_live`` - a paid user strategy bound to one MT5 profile. One
      active config per profile at a time. The plan gate in
      ``app.services.entitlements.require_user_live_strategy`` controls it.
    """

    __tablename__ = "strategy_configs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_strategy_configs_tenant_name"),
        CheckConstraint("track IN ('beacon_default', 'user_paper', 'user_live')", name="ck_strategy_configs_track"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_strategy_configs_status"),
        Index(
            "uq_strategy_configs_one_active_beacon_default_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=sql_text("track = 'beacon_default' AND status = 'active'"),
            sqlite_where=sql_text("track = 'beacon_default' AND status = 'active'"),
        ),
        Index(
            "uq_strategy_configs_one_active_user_paper_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=sql_text("track = 'user_paper' AND status = 'active'"),
            sqlite_where=sql_text("track = 'user_paper' AND status = 'active'"),
        ),
        Index(
            "uq_strategy_configs_one_active_user_live_per_profile",
            "mt5_profile_id",
            unique=True,
            postgresql_where=sql_text("track = 'user_live' AND status = 'active'"),
            sqlite_where=sql_text("track = 'user_live' AND status = 'active'"),
        ),
    )

    TRACK_BEACON_DEFAULT = "beacon_default"
    TRACK_USER_PAPER = "user_paper"
    TRACK_USER_LIVE = "user_live"
    STATUS_ACTIVE = "active"
    STATUS_INACTIVE = "inactive"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    name: Mapped[str] = mapped_column(String(120))
    track: Mapped[str] = mapped_column(String(20), default=TRACK_USER_PAPER, index=True)
    status: Mapped[str] = mapped_column(String(20), default=STATUS_ACTIVE, index=True)
    strategy_names: Mapped[str] = mapped_column(Text, default="[]")
    parameters_json: Mapped[str] = mapped_column(Text, default="{}")
    intelligence_mode: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Set on user_live rows only: the MT5 profile that runs this config.
    mt5_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("mt5_profiles.id"), nullable=True, index=True
    )
    # Live audit fields on the row (decided in Phase 1); audit events still
    # carry the full history.
    live_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    live_disabled_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )


class TenantStrategyScorecard(Base):
    """One saved results snapshot for one tenant strategy config version.

    A scorecard is built from closed trades only. It never mixes paper
    trades with live trades and never mixes two configs. The beacon
    default track reads live trades only. A user paper track reads
    paper trades only and shows the simulated-results disclaimer. A
    user live track reads live trades only and stays apart from the
    Beacon default scorecard.
    """

    __tablename__ = "tenant_strategy_scorecards"
    __table_args__ = (
        CheckConstraint(
            "track IN ('beacon_default', 'user_paper', 'user_live')",
            name="ck_tenant_scorecards_track",
        ),
        UniqueConstraint(
            "tenant_id", "strategy_config_id", "config_version", "track",
            name="uq_tenant_strategy_scorecards_config_version",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    strategy_config_id: Mapped[int] = mapped_column(ForeignKey("strategy_configs.id"), index=True)
    config_version: Mapped[int] = mapped_column(Integer, index=True)
    track: Mapped[str] = mapped_column(String(20), index=True)
    evaluation_stage: Mapped[str] = mapped_column(String(32), default="PAPER_TRADING", index=True)
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    expectancy: Mapped[float] = mapped_column(Float, default=0.0)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    sortino_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    average_win: Mapped[float] = mapped_column(Float, default=0.0)
    average_loss: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    maximum_consecutive_losses: Mapped[int] = mapped_column(Integer, default=0)
    total_realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    total_fees: Mapped[float] = mapped_column(Float, default=0.0)
    has_enough_evidence: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC), index=True
    )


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


class StrategyTradeAttribution(Base):
    __tablename__ = "strategy_trade_attribution"
    __table_args__ = (
        UniqueConstraint("entry_trade_id", "strategy_id", name="uq_strategy_attribution_entry_strategy"),
        Index("ix_strategy_attribution_cell", "strategy_id", "timeframe", "regime", "status"),
    )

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
    # Outcome labels: did price reach the entry take profit, and did the row
    # finish net positive. They answer different questions; the EV gate uses
    # hit_target and the scorecard uses net_positive.
    hit_target: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    net_positive: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # The levels as recorded at entry, so the label survives later stop moves.
    entry_stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Rule-set version; outcomes from different versions never mix.
    strategy_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class ResearchExperiment(Base):
    __tablename__ = "research_experiments"
    __table_args__ = (UniqueConstraint("tenant_id", "strategy_id", "artifact_hash", name="uq_research_tenant_strategy_artifact"),)

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    strategy_id: Mapped[str] = mapped_column(ForeignKey("strategy_registry.strategy_id"), index=True)
    evaluation_stage: Mapped[str] = mapped_column(String(32), index=True)
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    artifact_hash: Mapped[str] = mapped_column(String(64), index=True)
    artifact_json: Mapped[str] = mapped_column(Text)
    scorecard_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_scorecards.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)