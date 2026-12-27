"""Official feed collector for the Market Intelligence Engine.

One pass fetches one source, parses RSS or Atom, stores new items and writes a
health row. It never raises a provider error to the caller; the health row and
the returned summary carry the failure instead.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import MarketNews

from .contracts import SourceItem
from .feeds import parse_feed
from .sources import due_sources, record_health

Fetcher = Callable[[str, dict[str, str]], Awaitable[tuple[int, str]]]
USER_AGENT = "BeaconMarketIntelligence/1.0 (+https://beacon.local; contact: ops@beacon.local)"


def news_dedupe_hash(item: SourceItem) -> str:
    """Stable hash for one feed item. The source code is part of the key."""
    published = item.published_at.astimezone(UTC).isoformat()
    raw = "|".join(
        (
            item.source_code.strip().lower(),
            item.external_id.strip(),
            item.url.strip(),
            item.title.strip(),
            published,
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _default_fetcher(settings: Any) -> Fetcher:
    async def fetch(url: str, headers: dict[str, str]) -> tuple[int, str]:
        timeout = float(getattr(settings, "intelligence_source_timeout_seconds", 15.0) or 15.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            response = await client.get(url, headers=headers)
            return response.status_code, response.text

    return fetch


async def collect_source(
    db: Session,
    source: Any,
    *,
    fetcher: Fetcher | None = None,
    settings: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch one source and store its new items.

    Returns ``{"source": code, "ok": bool, "fetched": n, "stored": n,
    "skipped": n, "error": code|None}``.
    """
    code = str(getattr(source, "code", ""))
    if not bool(getattr(source, "enabled", False)):
        return {"source": code, "ok": False, "fetched": 0, "stored": 0, "skipped": 0, "error": "source_disabled"}
    if getattr(source, "terms_reviewed_at", None) is None:
        record_health(db, source, ok=False, error_code="terms_not_reviewed", now=now)
        return {"source": code, "ok": False, "fetched": 0, "stored": 0, "skipped": 0, "error": "terms_not_reviewed"}

    fetch = fetcher or _default_fetcher(settings)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"}
    try:
        status, text = await fetch(str(getattr(source, "url", "")), headers)
    except Exception:  # noqa: BLE001 - provider errors become health rows
        record_health(db, source, ok=False, error_code="fetch_failed", now=now)
        return {"source": code, "ok": False, "fetched": 0, "stored": 0, "skipped": 0, "error": "fetch_failed"}

    if status >= 400:
        record_health(db, source, ok=False, http_status=status, error_code="http_error", now=now)
        return {"source": code, "ok": False, "fetched": 0, "stored": 0, "skipped": 0, "error": "http_error"}

    try:
        items = parse_feed(text, code, now=now)
    except ValueError:
        record_health(db, source, ok=False, http_status=status, error_code="parse_failed", now=now)
        return {"source": code, "ok": False, "fetched": 0, "stored": 0, "skipped": 0, "error": "parse_failed"}

    stored = 0
    skipped = 0
    collected_at = now or datetime.now(UTC)
    for item in items:
        digest = news_dedupe_hash(item)
        existing = db.scalar(
            select(MarketNews.id).where(
                MarketNews.source_id == source.id,
                MarketNews.dedupe_hash == digest,
            )
        )
        if existing is not None:
            skipped += 1
            continue
        db.add(
            MarketNews(
                source_id=source.id,
                external_id=item.external_id[:200],
                url=item.url[:1000],
                title=item.title[:500],
                summary=item.summary[:4000],
                published_at=item.published_at,
                collected_at=collected_at,
                currencies_json=json.dumps(list(item.currencies)),
                category="",
                sentiment="neutral",
                importance="medium",
                confidence=0.0,
                facts_json=json.dumps({"collector": "feed"}),
                dedupe_hash=digest,
            )
        )
        stored += 1
    if stored:
        db.commit()

    record_health(db, source, ok=True, http_status=status, items=len(items), now=now)
    return {
        "source": code,
        "ok": True,
        "fetched": len(items),
        "stored": stored,
        "skipped": skipped,
        "error": None,
    }


async def collect_due_sources(
    db: Session,
    *,
    fetcher: Fetcher | None = None,
    settings: Any = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Run one pass over every due source. Returns one summary per source."""
    results: list[dict[str, Any]] = []
    for source in due_sources(db, now):
        results.append(await collect_source(db, source, fetcher=fetcher, settings=settings, now=now))
    return results


__all__ = ["collect_due_sources", "collect_source", "news_dedupe_hash"]
