"""Opt-in public leaderboard from paper scorecards only (TODO item 16).

Rows are created only after explicit consent. The public view shows only a
pseudonym, the strategy name, and paper scorecard metrics. It never shows a
tenant id, user id, email, account size, or live results.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class LeaderboardEntry(Base):
    __tablename__ = "leaderboard_entries"
    __table_args__ = (
        CheckConstraint("track = 'user_paper'", name="ck_leaderboard_entries_paper_only"),
        UniqueConstraint(
            "tenant_id",
            "strategy_config_id",
            "period",
            name="uq_leaderboard_entries_config_period",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_users.id"), nullable=True, index=True)
    strategy_config_id: Mapped[int] = mapped_column(
        ForeignKey("strategy_configs.id", ondelete="CASCADE"), index=True
    )
    config_version: Mapped[int] = mapped_column(Integer, default=1)
    track: Mapped[str] = mapped_column(String(20), default="user_paper", index=True)
    period: Mapped[str] = mapped_column(String(7), index=True)
    pseudonym: Mapped[str] = mapped_column(String(24))
    strategy_name: Mapped[str] = mapped_column(String(80))
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    total_return_pct: Mapped[float] = mapped_column(Float, default=0.0)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0)
    sharpe_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    opted_in: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    consent_version: Mapped[str] = mapped_column(String(20), default="")
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        index=True,
    )
