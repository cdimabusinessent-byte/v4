"""Refresh the macro_events table from the built-in high-impact calendar.

Usage:
    python tools/refresh_news_calendar.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings
from app.db import SessionLocal
from app.services.news_calendar import NewsCalendarService


def main() -> int:
    settings = Settings()
    db = SessionLocal()
    try:
        service = NewsCalendarService(settings, db=db)
        count = service.refresh(db)
        print(f"Refreshed macro_events: {count} new rows.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
