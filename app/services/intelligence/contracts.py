"""Shared contracts for the Market Intelligence Engine.

These dataclasses are the boundary between provider adapters and the
intelligence services. They carry no ORM rows and no provider key.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

SOURCE_KINDS = ("rss", "atom", "api", "html", "manual")
IMPORTANCE_LEVELS = ("low", "medium", "high", "critical")
EVENT_STATUSES = ("upcoming", "released", "updated", "historical")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(slots=True)
class SourceItem:
    """One news or announcement item returned by a provider adapter."""

    source_code: str
    external_id: str
    title: str
    url: str
    published_at: datetime
    summary: str = ""
    currencies: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.published_at = _utc(self.published_at)  # type: ignore[misc]


@dataclass(slots=True)
class CalendarEvent:
    """One economic calendar row returned by a provider adapter."""

    provider: str
    external_id: str
    title: str
    currency: str
    scheduled_at: datetime
    country: str = ""
    category: str = ""
    importance: str = "medium"
    actual: float | None = None
    forecast: float | None = None
    previous: float | None = None
    revised_previous: float | None = None
    status: str = "upcoming"
    source_url: str = ""

    def __post_init__(self) -> None:
        self.scheduled_at = _utc(self.scheduled_at)  # type: ignore[misc]
        if self.importance not in IMPORTANCE_LEVELS:
            self.importance = "medium"
        if self.status not in EVENT_STATUSES:
            self.status = "upcoming"


@dataclass(slots=True)
class HealthResult:
    """The result of one source poll, before it is stored."""

    ok: bool
    http_status: int | None = None
    items: int = 0
    error_code: str | None = None


__all__ = [
    "CalendarEvent",
    "HealthResult",
    "IMPORTANCE_LEVELS",
    "SOURCE_KINDS",
    "SourceItem",
    "EVENT_STATUSES",
]
