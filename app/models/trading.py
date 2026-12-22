from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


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
    signal_engine_direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    signal_engine_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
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
    strategy_config_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_configs.id"), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


class SignalJournal(Base):
    __tablename__ = "signal_journals"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    trade_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(20), index=True)
    signal: Mapped[str] = mapped_column(String(12))
    direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    candle_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    news_context: Mapped[str | None] = mapped_column(Text, nullable=True)
    strategy_config_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    strategy_config_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    signal_engine_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    strategy_execution_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )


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
    # Lowest price seen while the position was open, and the first time each
    # level was observed. They decide the outcome label without the exit fill.
    lowest_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_reached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stop_reached_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    policy_json: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )