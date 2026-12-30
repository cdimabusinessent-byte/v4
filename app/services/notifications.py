"""In-app notices for one tenant (M6) with categories, snooze and preferences.

The server writes a notice when something needs the tenant's eye: a
trial that ends, a payment that fails, a privacy request that finishes.
A signed-in user reads the list, marks notices read or snoozes one for an
hour, and can mute alert categories. Notices never carry passwords, keys
or other secrets.

The browser never decides a category or an unread count. Both come from
the stored notice kind and the stored rows here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import NotificationPreference, TenantNotification
from app.services.tenancy import TenantScope

LIST_LIMIT = 50
SNOOZE_DEFAULT_MINUTES = 60
SNOOZE_MAX_MINUTES = 1440
DIGEST_FREQUENCIES = ("off", "daily", "weekly")

# Alert center tabs. The key is stable; the label is shown in the UI.
CATEGORY_LABELS: dict[str, str] = {
    "signal": "Signal",
    "price": "Price",
    "event": "Event",
    "risk": "Risk",
    "billing": "Billing",
    "system": "System",
}
NOTICE_CATEGORIES: tuple[str, ...] = tuple(CATEGORY_LABELS)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def notice_category(kind: str) -> str:
    """Map a stored notice kind to one alert-center category."""
    code = (kind or "").upper()
    if code == "BILLING":
        return "billing"
    if code == "INTELLIGENCE":
        return "event"
    if code.startswith("AI_EVENT_"):
        return "risk"
    if code.startswith("SIGNAL"):
        return "signal"
    if code.startswith("PRICE"):
        return "price"
    if code.startswith("RISK"):
        return "risk"
    return "system"


def _notice_link(kind: str) -> tuple[str, str]:
    """Return the deep link for a notice kind. Unknown kinds open Account."""
    code = (kind or "").upper()
    if code.startswith("AI_EVENT_"):
        return "/ui/companion", "Open Beacon AI"
    if code == "BILLING":
        return "/ui/billing", "Open billing"
    if code == "INTELLIGENCE":
        return "/ui/market-intelligence", "Open Market Intelligence"
    return "/ui/account", "Open account"


def _is_snoozed(item: TenantNotification, now: datetime) -> bool:
    until = _aware(item.snoozed_until)
    return bool(until is not None and until > now)


def _row(item: TenantNotification, now: datetime | None = None) -> dict[str, Any]:
    stamp = now or datetime.now(UTC)
    created = _aware(item.created_at)
    read = _aware(item.read_at)
    snoozed = _aware(item.snoozed_until)
    category = notice_category(item.kind)
    href, link_label = _notice_link(item.kind)
    return {
        "id": item.id,
        "title": item.title,
        "body": item.body,
        "kind": item.kind,
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "href": href,
        "link_label": link_label,
        "created_at": created.isoformat() if created else None,
        "read_at": read.isoformat() if read else None,
        "is_read": read is not None,
        "snoozed_until": snoozed.isoformat() if snoozed else None,
        "is_snoozed": bool(snoozed is not None and snoozed > stamp),
    }


def _in_quiet_hours(now: datetime, start: int | None, end: int | None) -> bool:
    if start is None or end is None:
        return False
    if start == end:
        return False
    hour = now.hour
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def _quiet_until(now: datetime, start: int | None, end: int | None) -> datetime | None:
    if start is None or end is None or start == end:
        return None
    if not _in_quiet_hours(now, start, end):
        return None
    # Find the next end hour.
    if start < end:
        candidate = now.replace(hour=end, minute=0, second=0, microsecond=0)
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        return candidate
    # wrap around midnight
    if now.hour >= start:
        candidate = (now + timedelta(days=1)).replace(hour=end, minute=0, second=0, microsecond=0)
    else:
        candidate = now.replace(hour=end, minute=0, second=0, microsecond=0)
    return candidate


def notify(db: Session, tenant_id: str, title: str, body: str, kind: str = "INFO") -> TenantNotification:
    """Write one notice. The caller commits.

    Delivery respects the tenant's quiet hours: a notice created during
    quiet hours is stored but snoozed until quiet hours end, so it does not
    surface in the active inbox until then.
    """
    row = TenantNotification(tenant_id=tenant_id, title=title[:200], body=body, kind=kind[:40])
    db.add(row)
    db.flush()
    pref = db.get(NotificationPreference, tenant_id)
    if pref is not None:
        until = _quiet_until(datetime.now(UTC), pref.quiet_hours_start, pref.quiet_hours_end)
        if until is not None:
            row.snoozed_until = until
            db.add(row)
            db.flush()
    return row


def _muted_categories(db: Session, tenant_id: str) -> set[str]:
    row = db.get(NotificationPreference, tenant_id)
    if row is None:
        return set()
    try:
        parsed = json.loads(row.muted_categories or "[]")
    except ValueError:
        parsed = []
    if not isinstance(parsed, list):
        return set()
    return {str(item).strip().lower() for item in parsed if str(item).strip().lower() in CATEGORY_LABELS}


def get_preferences(db: Session, scope: TenantScope) -> dict[str, Any]:
    """Return the tenant's alert preferences and the category list."""
    row = db.get(NotificationPreference, scope.tenant_id)
    muted = sorted(_muted_categories(db, scope.tenant_id))
    return {
        "muted_categories": muted,
        "quiet_hours_start": row.quiet_hours_start if row is not None else None,
        "quiet_hours_end": row.quiet_hours_end if row is not None else None,
        "digest_frequency": row.digest_frequency if row is not None else "off",
        "categories": [
            {"key": key, "label": CATEGORY_LABELS[key], "muted": key in muted}
            for key in NOTICE_CATEGORIES
        ],
    }


def _hour_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        hour = int(value)
    except (TypeError, ValueError):
        return None
    if 0 <= hour <= 23:
        return hour
    return None


def set_preferences(db: Session, scope: TenantScope, updates: dict[str, Any]) -> dict[str, Any]:
    """Update the tenant's alert preferences. Only known fields are accepted."""
    row = db.get(NotificationPreference, scope.tenant_id)
    if row is None:
        row = NotificationPreference(tenant_id=scope.tenant_id, muted_categories="[]")
        db.add(row)
    if "muted_categories" in updates:
        raw = updates.get("muted_categories") or []
        if not isinstance(raw, (list, tuple, set)):
            raw = []
        known = sorted(
            {str(item).strip().lower() for item in raw if str(item).strip().lower() in CATEGORY_LABELS}
        )
        row.muted_categories = json.dumps(known)
    if "quiet_hours_start" in updates:
        row.quiet_hours_start = _hour_or_none(updates.get("quiet_hours_start"))
    if "quiet_hours_end" in updates:
        row.quiet_hours_end = _hour_or_none(updates.get("quiet_hours_end"))
    if "digest_frequency" in updates:
        value = str(updates.get("digest_frequency") or "off").strip().lower()
        row.digest_frequency = value if value in DIGEST_FREQUENCIES else "off"
    db.add(row)
    db.commit()
    return get_preferences(db, scope)


def list_notifications(
    db: Session,
    scope: TenantScope,
    *,
    category: str | None = None,
    include_snoozed: bool = False,
) -> dict[str, Any]:
    """Return active notices for the tenant, with unread count and tabs.

    Muted categories and snoozed notices are excluded from the list and
    from the unread count. ``category`` narrows the returned items, but the
    unread count and tab counts stay for every active category.
    """
    now = datetime.now(UTC)
    muted = _muted_categories(db, scope.tenant_id)
    wanted = (category or "").strip().lower()
    if wanted not in CATEGORY_LABELS:
        wanted = ""
    rows = db.scalars(
        select(TenantNotification)
        .where(TenantNotification.tenant_id == scope.tenant_id)
        .order_by(TenantNotification.created_at.desc(), TenantNotification.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    active: list[tuple[TenantNotification, str]] = []
    counts = {key: 0 for key in NOTICE_CATEGORIES}
    for row in rows:
        item_category = notice_category(row.kind)
        if item_category in muted:
            continue
        if _is_snoozed(row, now) and not include_snoozed:
            continue
        counts[item_category] += 1
        active.append((row, item_category))
    unread = sum(1 for row, _ in active if row.read_at is None)
    if wanted:
        active = [(row, item_category) for row, item_category in active if item_category == wanted]
    return {
        "notifications": [_row(row, now) for row, _ in active],
        "unread_count": int(unread),
        "category": wanted or None,
        "muted_categories": sorted(muted),
        "categories": [
            {"key": key, "label": CATEGORY_LABELS[key], "count": counts[key]}
            for key in NOTICE_CATEGORIES
        ],
    }


def mark_read(db: Session, scope: TenantScope, notification_id: int) -> dict[str, Any] | None:
    """Mark one of this tenant's notices read. Returns the row, or None."""
    row = db.scalar(
        select(TenantNotification).where(
            TenantNotification.id == notification_id,
            TenantNotification.tenant_id == scope.tenant_id,
        )
    )
    if row is None:
        return None
    if row.read_at is None:
        row.read_at = datetime.now(UTC)
        db.add(row)
        db.commit()
    return _row(row)


def snooze(
    db: Session,
    scope: TenantScope,
    notification_id: int,
    minutes: int = SNOOZE_DEFAULT_MINUTES,
) -> dict[str, Any] | None:
    """Hide one notice until a later time. Returns the row, or None."""
    row = db.scalar(
        select(TenantNotification).where(
            TenantNotification.id == notification_id,
            TenantNotification.tenant_id == scope.tenant_id,
        )
    )
    if row is None:
        return None
    try:
        span = int(minutes)
    except (TypeError, ValueError):
        span = SNOOZE_DEFAULT_MINUTES
    span = max(1, min(span, SNOOZE_MAX_MINUTES))
    row.snoozed_until = datetime.now(UTC) + timedelta(minutes=span)
    db.add(row)
    db.commit()
    return _row(row)


def mark_all_read(db: Session, scope: TenantScope) -> int:
    """Mark every unread notice of this tenant read. Returns the count."""
    rows = db.scalars(
        select(TenantNotification).where(
            TenantNotification.tenant_id == scope.tenant_id,
            TenantNotification.read_at.is_(None),
        )
    ).all()
    for row in rows:
        row.read_at = datetime.now(UTC)
        db.add(row)
    db.commit()
    return len(rows)
