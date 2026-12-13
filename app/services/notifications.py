"""In-app notices for one tenant (M6).

The server writes a notice when something needs the tenant's eye: a
trial that ends, a payment that fails, a privacy request that finishes.
A signed-in user reads the list and marks notices read. Notices never
carry passwords, keys or other secrets.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import TenantNotification
from app.services.tenancy import TenantScope

LIST_LIMIT = 50


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _row(item: TenantNotification) -> dict[str, Any]:
    created = _aware(item.created_at)
    read = _aware(item.read_at)
    return {
        "id": item.id,
        "title": item.title,
        "body": item.body,
        "kind": item.kind,
        "created_at": created.isoformat() if created else None,
        "read_at": read.isoformat() if read else None,
        "is_read": read is not None,
    }


def notify(db: Session, tenant_id: str, title: str, body: str, kind: str = "INFO") -> TenantNotification:
    """Write one notice. The caller commits."""
    row = TenantNotification(tenant_id=tenant_id, title=title[:200], body=body, kind=kind[:40])
    db.add(row)
    db.flush()
    return row


def list_notifications(db: Session, scope: TenantScope) -> dict[str, Any]:
    unread = db.scalar(
        select(func.count(TenantNotification.id)).where(
            TenantNotification.tenant_id == scope.tenant_id,
            TenantNotification.read_at.is_(None),
        )
    ) or 0
    rows = db.scalars(
        select(TenantNotification)
        .where(TenantNotification.tenant_id == scope.tenant_id)
        .order_by(TenantNotification.created_at.desc(), TenantNotification.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    return {"notifications": [_row(r) for r in rows], "unread_count": int(unread)}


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
