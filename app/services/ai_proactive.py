"""Proactive event companion (docs/AI_COMPANION_PLAN.md, Phase F).

Events are notices, never actions. A notice is written only when:

* the global proactive switch is on;
* the user opted in;
* the tenant is not in a halt;
* the local hour is outside quiet hours (22:00 to 07:00);
* no proactive notice was written for this tenant in the last
  ``ai_companion_proactive_min_seconds``.

The notice reuses ``TenantNotification`` for storage and ``push.queue`` for a
short generic wake-up. The companion never calls the model for a tick or an
event. The event text contains no balance and no secret.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    AiIdempotencyKey,
    AiUserPreference,
    PushSubscription,
    RiskControlState,
    TenantNotification,
    TenantRuntimeState,
)
from app.services import notifications as notification_service
from app.services import push as push_service
from app.services.tenancy import TenantScope, set_database_tenant

logger = logging.getLogger("beacon.companion.proactive")

EVENT_PREFIX = "AI_EVENT_"
# One fixed key per tenant in the existing unique idempotency table. The row
# is claimed with an insert or a conditional update, so two events at the
# same instant cannot both pass the throttle.
THROTTLE_KEY = "proactive-throttle"
EVENT_KINDS = (
    "position_opened",
    "partial_target",
    "near_stop",
    "target_hit",
    "stopped_out",
    "daily_loss_limit",
    "halt_set",
)
QUIET_START_HOUR = 22
QUIET_END_HOUR = 7

EVENT_MESSAGES: dict[str, tuple[str, str]] = {
    "position_opened": (
        "Position opened",
        "A position opened{symbol_text}. Open Beacon AI to review the plan.",
    ),
    "partial_target": (
        "Profit target level reached",
        "A position reached its partial target level{symbol_text}. Beacon AI can explain the stored exit plan.",
    ),
    "near_stop": (
        "Price near the stop",
        "Price is near the stop{symbol_text}. The stop and risk limits are unchanged.",
    ),
    "target_hit": (
        "Target reached",
        "Price reached the target{symbol_text}. Beacon AI can explain the stored exit state.",
    ),
    "stopped_out": (
        "Stop reached",
        "Price reached the stop{symbol_text}. The stored trade result is now in Beacon.",
    ),
    "daily_loss_limit": (
        "Daily loss limit reached",
        "Today's stored loss reached the risk limit. New entries are blocked by the risk engine.",
    ),
    "halt_set": (
        "Halt set",
        "A halt was set for this workspace. Beacon AI stays quiet while the halt is active.",
    ),
}


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).astimezone(UTC).isoformat()


def _local_hour(value: datetime | None) -> int:
    stamp = value or datetime.now().astimezone()
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone()
    return stamp.hour


def _quiet(hour: int) -> bool:
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


def _event_row(row: TenantNotification) -> dict[str, Any]:
    kind = str(row.kind or "")
    event_type = kind[len(EVENT_PREFIX):] if kind.startswith(EVENT_PREFIX) else kind
    return {
        "id": row.id,
        "event_type": event_type,
        "kind": kind,
        "title": row.title,
        "body": row.body,
        "created_at": _iso(row.created_at),
    }


def _default_session_factory() -> Callable[[], Session]:
    from app.database import SessionLocal

    return SessionLocal


class ProactiveDispatchQueue:
    """Background push dispatch with a fresh session per job.

    ``emit_event`` only adds a job to this queue. The worker sends the push
    after the request or risk check has finished, so a slow push service
    cannot delay trading or risk work. Tests can inject a session factory for
    their own database.
    """

    def __init__(self, *, session_factory: Callable[[], Session] | None = None) -> None:
        self._session_factory = session_factory
        self._jobs: queue.Queue[tuple[Settings, str, int]] = queue.Queue()
        self._condition = threading.Condition()
        self._pending = 0
        self._worker: threading.Thread | None = None

    def enqueue(self, settings: Settings, *, tenant_id: str, user_id: int) -> None:
        with self._condition:
            self._pending += 1
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._run,
                    name="beacon-proactive-push",
                    daemon=True,
                )
                self._worker.start()
        self._jobs.put((settings, str(tenant_id), int(user_id)))

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                settings, tenant_id, user_id = job
                factory = self._session_factory or _default_session_factory()
                push_service.dispatch_for_user(
                    settings,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    session_factory=factory,
                )
            except Exception:
                logger.exception("Proactive push dispatch failed")
            finally:
                self._jobs.task_done()
                with self._condition:
                    self._pending -= 1
                    if self._pending <= 0:
                        self._pending = 0
                        self._condition.notify_all()

    def wait(self, timeout: float = 5.0) -> bool:
        """Wait until all queued jobs finish. Returns False on timeout."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._condition:
            while self._pending > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


DEFAULT_DISPATCHER = ProactiveDispatchQueue()


def wait_for_proactive_dispatches(timeout: float = 5.0) -> bool:
    """Wait for the default background push queue to drain."""
    return DEFAULT_DISPATCHER.wait(timeout)


def list_stored_events(
    db: Session,
    scope: TenantScope,
    *,
    after_id: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """Return stored companion events for one tenant, newest first."""
    set_database_tenant(db, scope.tenant_id)
    floor = max(0, int(after_id or 0))
    if scope.actor_user_id is not None:
        opted_in = db.scalar(
            select(AiUserPreference.id).where(
                AiUserPreference.tenant_id == scope.tenant_id,
                AiUserPreference.user_id == scope.actor_user_id,
                AiUserPreference.enabled.is_(True),
                AiUserPreference.proactive_enabled.is_(True),
            )
        )
        if opted_in is None:
            return {"events": [], "last_event_id": floor}
    rows = db.scalars(
        select(TenantNotification)
        .where(
            TenantNotification.tenant_id == scope.tenant_id,
            TenantNotification.kind.like(f"{EVENT_PREFIX}%"),
            TenantNotification.id > floor,
        )
        .order_by(TenantNotification.id.desc())
        .limit(min(max(int(limit or 20), 1), 50))
    ).all()
    events = [_event_row(row) for row in rows]
    last_id = max([floor, *[int(row.id) for row in rows]]) if rows else floor
    return {"events": events, "last_event_id": last_id}


class AiProactiveService:
    def __init__(
        self,
        settings: Settings,
        *,
        dispatcher: ProactiveDispatchQueue | None = None,
    ) -> None:
        self.settings = settings
        self.dispatcher = dispatcher if dispatcher is not None else DEFAULT_DISPATCHER

    def enabled(self) -> bool:
        return bool(getattr(self.settings, "ai_companion_proactive_enabled", False))

    def min_seconds(self) -> int:
        value = getattr(self.settings, "ai_companion_proactive_min_seconds", 3600)
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 3600

    def _skipped(self, event_type: str, reason: str) -> dict[str, Any]:
        return {
            "sent": False,
            "reason": reason,
            "event_type": event_type,
            "notification_id": None,
            "push_ids": [],
            "dispatch_scheduled": False,
            "events": [],
        }

    def _opted_in_users(self, db: Session, scope: TenantScope) -> list[int | None]:
        set_database_tenant(db, scope.tenant_id)
        statement = select(AiUserPreference).where(
            AiUserPreference.tenant_id == scope.tenant_id,
            AiUserPreference.enabled.is_(True),
            AiUserPreference.proactive_enabled.is_(True),
        )
        if scope.actor_user_id is not None:
            statement = statement.where(AiUserPreference.user_id == scope.actor_user_id)
        rows = db.scalars(statement).all()
        return [row.user_id for row in rows]

    @staticmethod
    def _is_halted(db: Session, scope: TenantScope) -> bool:
        set_database_tenant(db, scope.tenant_id)
        runtime = db.get(TenantRuntimeState, scope.tenant_id)
        if runtime is not None and bool(runtime.emergency_halt_enabled):
            return True
        risk_stop = db.scalar(
            select(RiskControlState.scope)
            .where(
                RiskControlState.tenant_id == scope.tenant_id,
                RiskControlState.emergency_stop_enabled.is_(True),
            )
            .limit(1)
        )
        return risk_stop is not None

    @staticmethod
    def _last_event_time(db: Session, scope: TenantScope) -> datetime | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(TenantNotification.created_at)
            .where(
                TenantNotification.tenant_id == scope.tenant_id,
                TenantNotification.kind.like(f"{EVENT_PREFIX}%"),
            )
            .order_by(TenantNotification.created_at.desc(), TenantNotification.id.desc())
            .limit(1)
        )

    def _claim_throttle(self, db: Session, scope: TenantScope, now_utc: datetime) -> bool:
        set_database_tenant(db, scope.tenant_id)
        threshold = now_utc - timedelta(seconds=self.min_seconds())
        guard = AiIdempotencyKey(
            tenant_id=scope.tenant_id,
            idempotency_key=THROTTLE_KEY,
            status="PROACTIVE",
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(guard)
        try:
            db.commit()
            return True
        except IntegrityError:
            db.rollback()
        result = db.execute(
            update(AiIdempotencyKey)
            .where(
                AiIdempotencyKey.tenant_id == scope.tenant_id,
                AiIdempotencyKey.idempotency_key == THROTTLE_KEY,
                AiIdempotencyKey.updated_at <= threshold,
            )
            .values(updated_at=now_utc, status="PROACTIVE")
        )
        db.commit()
        return int(result.rowcount or 0) == 1

    @staticmethod
    def _release_throttle(db: Session, scope: TenantScope) -> None:
        try:
            db.rollback()
            set_database_tenant(db, scope.tenant_id)
            db.execute(
                delete(AiIdempotencyKey).where(
                    AiIdempotencyKey.tenant_id == scope.tenant_id,
                    AiIdempotencyKey.idempotency_key == THROTTLE_KEY,
                )
            )
            db.commit()
        except Exception:
            db.rollback()

    @staticmethod
    def _message(event_type: str, symbol: str | None) -> tuple[str, str]:
        title, template = EVENT_MESSAGES[event_type]
        cleaned = str(symbol or "").strip()
        symbol_text = f" on {cleaned}" if cleaned else ""
        return title, template.format(symbol_text=symbol_text)

    def emit_event(
        self,
        db: Session,
        scope: TenantScope,
        event_type: str,
        *,
        symbol: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Write one proactive notice and push item, or explain why it is skipped."""
        kind = str(event_type or "").strip().lower()
        if kind not in EVENT_KINDS:
            raise ValueError(f"Unknown proactive event: {event_type}")
        if not self.enabled():
            return self._skipped(kind, "proactive_disabled")
        users = self._opted_in_users(db, scope)
        if not users:
            return self._skipped(kind, "opt_out")
        if self._is_halted(db, scope):
            return self._skipped(kind, "halted")
        stamp = now or datetime.now().astimezone()
        if _quiet(_local_hour(stamp)):
            return self._skipped(kind, "quiet_hours")
        now_utc = _as_utc(stamp).astimezone(UTC)
        last = self._last_event_time(db, scope)
        if last is not None:
            elapsed = (now_utc - _as_utc(last).astimezone(UTC)).total_seconds()
            if elapsed < self.min_seconds():
                return self._skipped(kind, "throttled")
        if not self._claim_throttle(db, scope, now_utc):
            return self._skipped(kind, "throttled")

        try:
            title, body = self._message(kind, symbol)
            set_database_tenant(db, scope.tenant_id)
            row = notification_service.notify(
                db,
                scope.tenant_id,
                title,
                body,
                kind=f"{EVENT_PREFIX}{kind}"[:40],
            )
            row.created_at = now_utc
            db.add(row)
            severity = "WARNING" if kind in {"near_stop", "stopped_out", "daily_loss_limit", "halt_set"} else "INFO"
            push_ids: list[int] = []
            scheduled = 0
            for user_id in users:
                item = push_service.queue(
                    db,
                    tenant_id=scope.tenant_id,
                    user_id=user_id,
                    category="AI_EVENT",
                    severity=severity,
                    message=body,
                    url_path="/ui/companion",
                )
                push_ids.append(item.id)
                if user_id is not None and self._has_active_subscription(
                    db, scope.tenant_id, int(user_id)
                ):
                    self.dispatcher.enqueue(
                        self.settings,
                        tenant_id=scope.tenant_id,
                        user_id=int(user_id),
                    )
                    scheduled += 1
            db.refresh(row)
        except Exception:
            self._release_throttle(db, scope)
            raise
        return {
            "sent": True,
            "reason": None,
            "event_type": kind,
            "notification_id": row.id,
            "push_ids": push_ids,
            "dispatch_scheduled": scheduled > 0,
            "event": _event_row(row),
        }

    @staticmethod
    def _has_active_subscription(db: Session, tenant_id: str, user_id: int) -> bool:
        set_database_tenant(db, tenant_id)
        row = db.scalar(
            select(PushSubscription.id)
            .where(
                PushSubscription.tenant_id == tenant_id,
                PushSubscription.user_id == user_id,
                PushSubscription.revoked_at.is_(None),
            )
            .limit(1)
        )
        return row is not None

    def events(
        self,
        db: Session,
        scope: TenantScope,
        *,
        after_id: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        return list_stored_events(db, scope, after_id=after_id, limit=limit)
