from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .tenancy import Base


class MacroSnapshot(Base):
    """One saved macro data read for the fundamental bias (plan point 1).

    The table is global, not tenant-scoped: all tenants read the same public
    macro data. It is therefore outside the tenant RLS manifest on purpose.
    Values are dated by ``as_of`` and only observations on or before that date
    are used to build the bias score.
    """

    __tablename__ = "macro_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    source: Mapped[str] = mapped_column(String(80), default="treasury+fred")
    dxy_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    real_yield_10y: Mapped[float | None] = mapped_column(Float, nullable=True)
    breakeven_10y: Mapped[float | None] = mapped_column(Float, nullable=True)
    cpi_yoy: Mapped[float | None] = mapped_column(Float, nullable=True)
    fed_funds: Mapped[float | None] = mapped_column(Float, nullable=True)
    fomc_next_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    macro_bias: Mapped[float] = mapped_column(Float, default=0.0)
    macro_bias_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    proxy_label: Mapped[str] = mapped_column(String(120), default="")
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class MacroEvent(Base):
    """A high-impact news event used by the stand-aside window (plan point 6).

    Global table, like macro_snapshots. Refreshed by tools/refresh_news_calendar.py.
    """

    __tablename__ = "macro_events"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    event_type: Mapped[str] = mapped_column(String(20), index=True)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    source: Mapped[str] = mapped_column(String(80), default="static")
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
