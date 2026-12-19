"""Free high-impact news calendar and stand-aside window (plan point 6).

The service keeps a small in-memory list of known high-impact events
(FOMC, CPI, NFP). It does not call the network; the dates are refreshed
by editing this list. A stand-aside window blocks new entries around each
event.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any


@dataclass(slots=True)
class NewsEvent:
    event_type: str
    event_time: datetime
    source: str = "static"


# Known high-impact events (UTC). Refresh this list periodically.
_HIGH_IMPACT_EVENTS: list[tuple[str, datetime]] = [
    ("FOMC", datetime(2026, 1, 28, 19, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 3, 18, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 4, 29, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 6, 17, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 7, 29, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 9, 16, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 10, 28, 18, 0, tzinfo=timezone.utc)),
    ("FOMC", datetime(2026, 12, 16, 19, 0, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 1, 13, 13, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 2, 11, 13, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 3, 11, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 4, 10, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 5, 12, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 6, 10, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 8, 12, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 9, 11, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 10, 13, 12, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 11, 12, 13, 30, tzinfo=timezone.utc)),
    ("CPI", datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 1, 9, 13, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 2, 6, 13, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 3, 6, 13, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 4, 3, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 5, 8, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 6, 5, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 7, 2, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 8, 7, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 9, 4, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 10, 2, 12, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 11, 6, 13, 30, tzinfo=timezone.utc)),
    ("NFP", datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc)),
]


class NewsCalendarService:
    def __init__(self, settings: Any, db: Any = None, events: list[NewsEvent] | None = None):
        self.settings = settings
        self.db = db
        if events is None:
            if db is not None:
                loaded = self._load_from_db(db)
                if loaded is not None:
                    events = loaded
            if events is None:
                types = {t.strip().upper() for t in str(getattr(settings, "news_high_impact_types", "FOMC,CPI,NFP")).split(",") if t.strip()}
                events = [NewsEvent(et, etime) for et, etime in _HIGH_IMPACT_EVENTS if et.upper() in types]
        self._events = list(events)

    def _load_from_db(self, db: Any) -> list[NewsEvent] | None:
        try:
            from app.models.macro import MacroEvent
            rows = db.query(MacroEvent).all()
        except Exception:
            return None
        if not rows:
            return None
        types = {t.strip().upper() for t in str(getattr(self.settings, "news_high_impact_types", "FOMC,CPI,NFP")).split(",") if t.strip()}
        out: list[NewsEvent] = []
        for row in rows:
            if str(row.event_type).upper() not in types:
                continue
            out.append(NewsEvent(str(row.event_type).upper(), row.event_time, str(row.source or "db")))
        return out if out else None

    def refresh(self, db: Any) -> int:
        """Upsert the static event list into the database. Returns count written."""
        try:
            from app.models.macro import MacroEvent
        except Exception:
            return 0
        types = {t.strip().upper() for t in str(getattr(self.settings, "news_high_impact_types", "FOMC,CPI,NFP")).split(",") if t.strip()}
        written = 0
        for et, etime in _HIGH_IMPACT_EVENTS:
            if et.upper() not in types:
                continue
            existing = db.query(MacroEvent).filter(MacroEvent.event_type == et, MacroEvent.event_time == etime).first()
            if existing is None:
                db.add(MacroEvent(event_type=et, event_time=etime, source="static"))
                written += 1
        try:
            db.commit()
        except Exception:
            db.rollback()
            return 0
        return written

    def events(self) -> list[NewsEvent]:
        return list(self._events)

    def next_event(self, as_of: datetime | None = None) -> NewsEvent | None:
        now = as_of or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        upcoming = [e for e in self._events if e.event_time >= now]
        if not upcoming:
            return None
        return min(upcoming, key=lambda e: e.event_time)

    def stand_aside(self, as_of: datetime | None = None) -> tuple[bool, str | None, NewsEvent | None]:
        """Return (blocked, reason, event) if inside the stand-aside window."""
        if not bool(getattr(self.settings, "news_stand_aside_enabled", False)):
            return False, None, None
        now = as_of or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        before = int(getattr(self.settings, "news_stand_aside_minutes_before", 60))
        after = int(getattr(self.settings, "news_stand_aside_minutes_after", 60))
        for event in self._events:
            delta = (event.event_time - now).total_seconds() / 60.0
            if -after <= delta <= before:
                reason = f"No new entries: {event.event_type} in {int(delta)} minutes." if delta >= 0 else f"No new entries: {event.event_type} {int(-delta)} minutes ago."
                return True, reason, event
        return False, None, None
