"""Refresh the free macro snapshot (plan point 1).

Usage:
    python tools/refresh_macro.py
    python tools/refresh_macro.py --force --database-url sqlite:///./macro_test.db

The script reads the settings from the environment and ``.env``. It uses the
US Treasury real yield XML feed and the public FRED CSV endpoint (or the FRED
API when ``FRED_API_KEY`` is set). It writes one row to ``macro_snapshots``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh the Beacon macro bias snapshot.")
    parser.add_argument("--database-url", default="", help="Override DATABASE_URL for this run.")
    parser.add_argument("--force", action="store_true", help="Ignore a fresh cache and fetch now.")
    args = parser.parse_args()

    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.config import Settings
    from app.models import MacroSnapshot
    from app.services.macro_data import MacroDataService

    settings = Settings()
    connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
    engine = create_engine(settings.database_url, connect_args=connect_args)
    # Only ensure this table exists. Normal databases get it from the migration.
    MacroSnapshot.__table__.create(engine, checkfirst=True)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    try:
        result = asyncio.run(MacroDataService(settings).refresh(db, force=args.force))
    finally:
        db.close()
        engine.dispose()

    as_of = str(result.get("as_of") or "")[:10]
    print(
        "Macro snapshot saved: "
        f"bias={float(result.get('macro_bias') or 0.0):+.4f} "
        f"allowed={bool(result.get('macro_bias_allowed'))} "
        f"as_of={as_of} cached={bool(result.get('cached'))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
