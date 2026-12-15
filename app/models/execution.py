from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class ExecutionRequest(Base):
    __tablename__ = "execution_requests"
    __table_args__ = (
        UniqueConstraint("account_scope", "idempotency_key", name="uq_execution_requests_account_scope_idempotency_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    account_scope: Mapped[str] = mapped_column(String(160), index=True, default="default")
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True)
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    signal_symbol: Mapped[str] = mapped_column(String(20), index=True)
    execution_symbol: Mapped[str] = mapped_column(String(20), index=True)
    action: Mapped[str] = mapped_column(String(8), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    strategy_config_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_configs.id"), nullable=True, index=True)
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


class ExecutionCostObservation(Base):
    __tablename__ = "execution_cost_observations"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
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
        UniqueConstraint("tenant_id", "provider", "execution_symbol", "session_label", name="uq_execution_cost_profile_tenant_scope"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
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