from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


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