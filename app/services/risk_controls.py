from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import RiskControlEvent, RiskControlState


class EmergencyStopService:
    """Durable global entry halt with an append-only operator audit trail."""

    SCOPE = "global"
    CONTROL_NAME = "emergency_entry_halt"

    def get_state(self, db: Session) -> dict[str, object]:
        state = db.get(RiskControlState, self.SCOPE)
        if state is None:
            return {
                "scope": self.SCOPE,
                "enabled": False,
                "reason": None,
                "changed_by": None,
                "activated_at": None,
                "changed_at": None,
                "blocks": ["BUY"],
                "exits_allowed": True,
            }
        return self._serialize_state(state)

    def set_state(self, db: Session, *, enabled: bool, reason: str, changed_by: str) -> dict[str, object]:
        normalized_reason = reason.strip()
        normalized_actor = changed_by.strip()
        if not normalized_reason:
            raise ValueError("A reason is required for every emergency-stop change.")
        if not normalized_actor:
            raise ValueError("An operator identity is required for every emergency-stop change.")

        now = datetime.now(UTC)
        state = db.get(RiskControlState, self.SCOPE)
        previous_enabled = bool(state.emergency_stop_enabled) if state is not None else False
        if state is None:
            state = RiskControlState(
                scope=self.SCOPE,
                emergency_stop_enabled=bool(enabled),
                reason=normalized_reason,
                changed_by=normalized_actor[:128],
                activated_at=now if enabled else None,
                changed_at=now,
            )
        else:
            state.emergency_stop_enabled = bool(enabled)
            state.reason = normalized_reason
            state.changed_by = normalized_actor[:128]
            state.changed_at = now
            if enabled and not previous_enabled:
                state.activated_at = now

        event = RiskControlEvent(
            scope=self.SCOPE,
            control_name=self.CONTROL_NAME,
            previous_enabled=previous_enabled,
            enabled=bool(enabled),
            reason=normalized_reason,
            changed_by=normalized_actor[:128],
            created_at=now,
        )
        db.add(state)
        db.add(event)
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        db.refresh(state)
        return self._serialize_state(state)

    def entry_block_reason(self, db: Session, action: str) -> str | None:
        if action.upper() != "BUY":
            return None
        state = db.get(RiskControlState, self.SCOPE)
        if state is None or not state.emergency_stop_enabled:
            return None
        return f"Risk block: emergency entry halt is active. Reason: {state.reason}"

    def list_events(self, db: Session, limit: int = 50) -> list[dict[str, object]]:
        events = db.scalars(
            select(RiskControlEvent)
            .where(RiskControlEvent.scope == self.SCOPE)
            .order_by(desc(RiskControlEvent.created_at), desc(RiskControlEvent.id))
            .limit(max(1, min(int(limit), 500)))
        ).all()
        return [
            {
                "id": event.id,
                "scope": event.scope,
                "control_name": event.control_name,
                "previous_enabled": event.previous_enabled,
                "enabled": event.enabled,
                "reason": event.reason,
                "changed_by": event.changed_by,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]

    @staticmethod
    def _serialize_state(state: RiskControlState) -> dict[str, object]:
        return {
            "scope": state.scope,
            "enabled": state.emergency_stop_enabled,
            "reason": state.reason,
            "changed_by": state.changed_by,
            "activated_at": state.activated_at.isoformat() if state.activated_at else None,
            "changed_at": state.changed_at.isoformat(),
            "blocks": ["BUY"],
            "exits_allowed": True,
        }
