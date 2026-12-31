from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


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


class RiskHistorySnapshot(Base):
    """One daily risk-usage snapshot per tenant account scope."""

    __tablename__ = "risk_history_snapshots"
    __table_args__ = (
        __import__("sqlalchemy").UniqueConstraint("tenant_id", "account_scope", "day_key", name="uq_risk_history_day"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True, default="local")
    account_scope: Mapped[str] = mapped_column(String(160), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    daily_loss_pct: Mapped[float] = mapped_column(Float, default=0.0)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    equity: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)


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