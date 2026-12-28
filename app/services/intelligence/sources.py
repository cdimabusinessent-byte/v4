"""Source registry and health for the Market Intelligence Engine.

The registry is a global list of public providers. A source starts disabled.
An operator must record the licence review date before it can be enabled.
This is a hard gate, not a comment: ``set_source_enabled`` raises without it.

No network call happens here. Collectors in Phase 2 read ``due_sources`` and
write back through ``record_health``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import IntelligenceSource, IntelligenceSourceHealth


class SourceNotReviewedError(ValueError):
    """Raised when a source is enabled before its access terms are reviewed."""


# Official publishers first. Aggregators are not added here.
OFFICIAL_SOURCES: tuple[dict[str, Any], ...] = (
    {
        "code": "federal_reserve",
        "name": "Federal Reserve",
        "kind": "rss",
        "url": "https://www.federalreserve.gov/feeds/press_all.xml",
    },
    {
        "code": "ecb",
        "name": "European Central Bank",
        "kind": "rss",
        "url": "https://www.ecb.europa.eu/rss/press.html",
    },
    {
        "code": "bank_of_england",
        "name": "Bank of England",
        "kind": "rss",
        "url": "https://www.bankofengland.co.uk/rss/news",
    },
    {
        "code": "bank_of_japan",
        "name": "Bank of Japan",
        "kind": "html",
        "url": "https://www.boj.or.jp/en/",
    },
    {
        "code": "bank_of_canada",
        "name": "Bank of Canada",
        "kind": "html",
        "url": "https://www.bankofcanada.ca/press/",
    },
    {
        "code": "rba",
        "name": "Reserve Bank of Australia",
        "kind": "html",
        "url": "https://www.rba.gov.au/media-releases/",
    },
    {
        "code": "snb",
        "name": "Swiss National Bank",
        "kind": "html",
        "url": "https://www.snb.ch/en/",
    },
    {
        "code": "rbnz",
        "name": "Reserve Bank of New Zealand",
        "kind": "html",
        "url": "https://www.rbnz.govt.nz/",
    },
    {
        "code": "us_bls",
        "name": "US Bureau of Labor Statistics",
        "kind": "html",
        "url": "https://www.bls.gov/",
    },
    {
        "code": "us_bea",
        "name": "US Bureau of Economic Analysis",
        "kind": "html",
        "url": "https://www.bea.gov/",
    },
    {
        "code": "us_census",
        "name": "US Census Bureau",
        "kind": "html",
        "url": "https://www.census.gov/",
    },
    {
        "code": "eurostat",
        "name": "Eurostat",
        "kind": "html",
        "url": "https://ec.europa.eu/eurostat",
    },
    {
        "code": "uk_ons",
        "name": "UK Office for National Statistics",
        "kind": "html",
        "url": "https://www.ons.gov.uk/",
    },
)

_OFFICIAL_BY_CODE = {item["code"]: item for item in OFFICIAL_SOURCES}
DEFAULT_TERMS_NOTE = "Not reviewed. Enable only after the access terms are recorded."


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def seed_sources_if_enabled(db: Session, settings: Any) -> int:
    """Seed the registry on startup only when the engine is enabled."""
    if not bool(getattr(settings, "intelligence_enabled", False)):
        return 0
    return seed_sources(db)


def seed_sources(db: Session) -> int:
    """Insert any missing official source. Return the number added.

    Existing rows are not changed, so an operator's edits survive a reseed.
    """
    added = 0
    for item in OFFICIAL_SOURCES:
        existing = db.scalar(select(IntelligenceSource).where(IntelligenceSource.code == item["code"]))
        if existing is not None:
            continue
        db.add(
            IntelligenceSource(
                code=item["code"],
                name=item["name"],
                kind=item["kind"],
                url=item["url"],
                enabled=False,
                poll_seconds=900,
                terms_note=DEFAULT_TERMS_NOTE,
            )
        )
        added += 1
    if added:
        db.commit()
    return added


def list_sources(db: Session, *, enabled: bool | None = None) -> list[IntelligenceSource]:
    statement = select(IntelligenceSource).order_by(IntelligenceSource.name)
    if enabled is not None:
        statement = statement.where(IntelligenceSource.enabled.is_(enabled))
    return list(db.scalars(statement).all())


def get_source(db: Session, code: str) -> IntelligenceSource | None:
    return db.scalar(select(IntelligenceSource).where(IntelligenceSource.code == str(code).strip()))


def set_source_enabled(
    db: Session,
    code: str,
    enabled: bool,
    *,
    reviewed_at: datetime | None = None,
    terms_note: str | None = None,
    poll_seconds: int | None = None,
) -> IntelligenceSource:
    """Enable or disable one source. Enabling needs a recorded terms review."""
    source = get_source(db, code)
    if source is None:
        raise LookupError(f"Unknown intelligence source: {code}")
    if reviewed_at is not None:
        source.terms_reviewed_at = _aware(reviewed_at)
    if terms_note is not None:
        source.terms_note = str(terms_note)
    if poll_seconds is not None:
        source.poll_seconds = max(30, int(poll_seconds))
    if enabled and source.terms_reviewed_at is None:
        raise SourceNotReviewedError(
            f"Source {source.code} needs a recorded terms review before it can be enabled."
        )
    source.enabled = bool(enabled)
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def is_due(source: IntelligenceSource, now: datetime | None = None) -> bool:
    """True when an enabled source has waited its poll interval."""
    if not source.enabled:
        return False
    checked = _aware(source.last_checked_at)
    if checked is None:
        return True
    return checked + timedelta(seconds=max(30, int(source.poll_seconds or 900))) <= _now(now)


def due_sources(db: Session, now: datetime | None = None) -> list[IntelligenceSource]:
    """Enabled sources whose poll interval and backoff both allow a poll."""
    current = _now(now)
    due: list[IntelligenceSource] = []
    for source in list_sources(db, enabled=True):
        if not is_due(source, current):
            continue
        latest = db.scalar(
            select(IntelligenceSourceHealth)
            .where(IntelligenceSourceHealth.source_id == source.id)
            .order_by(IntelligenceSourceHealth.checked_at.desc(), IntelligenceSourceHealth.id.desc())
            .limit(1)
        )
        next_attempt = _aware(latest.next_attempt_at) if latest is not None else None
        if next_attempt is not None and next_attempt > current:
            continue
        due.append(source)
    return due


def record_health(
    db: Session,
    source: IntelligenceSource,
    *,
    ok: bool,
    http_status: int | None = None,
    items: int = 0,
    error_code: str | None = None,
    now: datetime | None = None,
) -> IntelligenceSourceHealth:
    """Store one poll result and update the source's last check times."""
    checked = _now(now)
    success_at = _aware(source.last_success_at)
    if ok:
        success_at = checked
    delay = max(30, int(source.poll_seconds or 900))
    if not ok:
        delay = min(max(delay * 2, 60), 3600)
    health = IntelligenceSourceHealth(
        source_id=source.id,
        checked_at=checked,
        ok=bool(ok),
        http_status=http_status,
        items=max(0, int(items)),
        error_code=(str(error_code)[:80] if error_code else None),
        last_success_at=success_at,
        next_attempt_at=checked + timedelta(seconds=delay),
    )
    source.last_checked_at = checked
    source.last_success_at = success_at
    db.add(health)
    db.add(source)
    db.commit()
    db.refresh(health)
    return health


def health_history(db: Session, source_id: int, limit: int = 50) -> list[IntelligenceSourceHealth]:
    return list(
        db.scalars(
            select(IntelligenceSourceHealth)
            .where(IntelligenceSourceHealth.source_id == int(source_id))
            .order_by(IntelligenceSourceHealth.checked_at.desc(), IntelligenceSourceHealth.id.desc())
            .limit(min(max(int(limit), 1), 200))
        ).all()
    )


def source_status(db: Session) -> list[dict[str, Any]]:
    """Admin view: each source with its newest health row."""
    rows: Iterable[IntelligenceSource] = list_sources(db)
    result: list[dict[str, Any]] = []
    for source in rows:
        latest = db.scalar(
            select(IntelligenceSourceHealth)
            .where(IntelligenceSourceHealth.source_id == source.id)
            .order_by(IntelligenceSourceHealth.checked_at.desc(), IntelligenceSourceHealth.id.desc())
            .limit(1)
        )
        result.append(
            {
                "code": source.code,
                "name": source.name,
                "kind": source.kind,
                "enabled": bool(source.enabled),
                "terms_reviewed_at": _aware(source.terms_reviewed_at).isoformat() if source.terms_reviewed_at else None,
                "last_checked_at": _aware(source.last_checked_at).isoformat() if source.last_checked_at else None,
                "last_success_at": _aware(source.last_success_at).isoformat() if source.last_success_at else None,
                "url": source.url,
                "poll_seconds": int(source.poll_seconds or 900),
                "terms_note": source.terms_note or "",
                "latest_ok": bool(latest.ok) if latest else None,
                "latest_http_status": latest.http_status if latest else None,
                "latest_items": latest.items if latest else None,
                "latest_error": latest.error_code if latest else None,
                "next_attempt_at": _aware(latest.next_attempt_at).isoformat() if latest and latest.next_attempt_at else None,
            }
        )
    return result


__all__ = [
    "OFFICIAL_SOURCES",
    "SourceNotReviewedError",
    "due_sources",
    "get_source",
    "health_history",
    "is_due",
    "list_sources",
    "record_health",
    "seed_sources",
    "seed_sources_if_enabled",
    "set_source_enabled",
    "source_status",
]
