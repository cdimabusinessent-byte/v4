"""High-impact event notices through the existing tenant notification service.

The helper is opt-in per user preference and throttled, so one event cannot
flood a tenant with repeated notices.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import TenantNotification
from app.models.intelligence import EconomicEvent, IntelligenceUserPreference
from app.services.notifications import notify
from app.services.tenancy import TenantScope

IMPORTANCE_ORDER = {"low": 0, "medium": 1, "high": 2}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _meets_min_importance(event_importance: str, minimum: str) -> bool:
    return IMPORTANCE_ORDER.get(str(event_importance or "").lower(), 0) >= IMPORTANCE_ORDER.get(
        str(minimum or "high").lower(), 2
    )


def notify_high_impact_events(
    db: Session,
    settings: Any,
    *,
    tenant_id: str | None = None,
    now: datetime | None = None,
    throttle_minutes: int | None = None,
) -> int:
    """Write opt-in, throttled notices for upcoming high-impact events.

    Returns the number of notices created.
    """
    stamp = _aware(now) or datetime.now(UTC)
    throttle = throttle_minutes
    if throttle is None:
        throttle = int(getattr(settings, "intelligence_notification_throttle_minutes", 60) or 60)
    cutoff = stamp - timedelta(minutes=max(1, throttle))

    query = select(IntelligenceUserPreference)
    if tenant_id is not None:
        query = query.where(IntelligenceUserPreference.tenant_id == tenant_id)
    preferences = db.scalars(query).all()

    events = db.scalars(
        select(EconomicEvent).where(EconomicEvent.importance == "high")
    ).all()
    upcoming = [event for event in events if (_aware(event.scheduled_at) or stamp) >= stamp - timedelta(hours=1)]

    created = 0
    for preference in preferences:
        if not getattr(preference, "notify_events", True):
            continue
        minimum = getattr(preference, "min_importance", "high") or "high"
        lead_minutes = int(getattr(preference, "reminder_lead_minutes", 60) or 60)
        lead_cutoff = stamp + timedelta(minutes=max(1, lead_minutes))
        for event in upcoming:
            event_time = _aware(event.scheduled_at) or stamp
            if event_time < stamp - timedelta(minutes=5) or event_time > lead_cutoff:
                continue
            if not _meets_min_importance(event.importance, minimum):
                continue
            title = f"High-impact event: {event.title}"[:200]
            existing = db.scalar(
                select(TenantNotification.id).where(
                    TenantNotification.tenant_id == preference.tenant_id,
                    TenantNotification.title == title,
                    TenantNotification.created_at >= cutoff,
                )
            )
            if existing is not None:
                continue
            notice = notify(
                db,
                preference.tenant_id,
                title,
                f"{event.currency} {event.title} at {event.scheduled_at.isoformat() if event.scheduled_at else ''}".strip(),
                "INTELLIGENCE",
            )
            notice.created_at = stamp
            db.add(notice)
            db.flush()
            created += 1
            # Fire tenant event alert rules for this economic event.
            try:
                from app.services import alert_rules as alert_rule_service

                alert_rule_service.trigger_event_rules(
                    db,
                    TenantScope(tenant_id=str(preference.tenant_id)),
                    "economic_event",
                    f"Event alert: {event.title}",
                    f"{event.currency} {event.title}",
                )
            except Exception:
                pass

    if created:
        db.commit()
    return created
