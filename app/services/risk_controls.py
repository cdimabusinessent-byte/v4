from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import RiskControlEvent, RiskControlState
from app.services.tenancy import TenantScope, PlatformScope


class EmergencyStopService:
    """Durable tenant-scoped entry halt with an append-only operator audit trail.
    
    Uses tenant-qualified keys: tenant:{tenant_id}:emergency_entry_halt
    Platform scope uses: platform:emergency_entry_halt
    """

    CONTROL_NAME = "emergency_entry_halt"

    def _get_scope_key(self, scope: TenantScope | PlatformScope) -> str:
        """Generate tenant-qualified scope key."""
        if isinstance(scope, PlatformScope):
            return "platform:emergency_entry_halt"
        return f"tenant:{scope.tenant_id}:emergency_entry_halt"

    def _get_tenant_id(self, scope: TenantScope | PlatformScope) -> str:
        """Extract tenant_id from scope."""
        if isinstance(scope, PlatformScope):
            return "platform"
        return scope.tenant_id

    def get_state(self, db: Session, scope: TenantScope | PlatformScope) -> dict[str, Any]:
        scope_key = self._get_scope_key(scope)
        tenant_id = self._get_tenant_id(scope)
        state = db.get(RiskControlState, scope_key)
        if state is None:
            # Fallback to legacy global row for tenant "local"
            if tenant_id == "local":
                legacy_state = db.get(RiskControlState, "global")
                if legacy_state is not None:
                    return self._serialize_state(legacy_state, "global", "local")
            return {
                "scope": scope_key,
                "tenant_id": tenant_id,
                "enabled": False,
                "reason": None,
                "changed_by": None,
                "activated_at": None,
                "changed_at": None,
                "blocks": ["BUY"],
                "exits_allowed": True,
            }
        return self._serialize_state(state, scope_key, tenant_id)

    def set_state(self, db: Session, scope: TenantScope | PlatformScope, *, enabled: bool, reason: str, changed_by: str) -> dict[str, Any]:
        scope_key = self._get_scope_key(scope)
        tenant_id = self._get_tenant_id(scope)
        
        normalized_reason = reason.strip()
        normalized_actor = changed_by.strip()
        if not normalized_reason:
            raise ValueError("A reason is required for every emergency-stop change.")
        if not normalized_actor:
            raise ValueError("An operator identity is required for every emergency-stop change.")

        now = datetime.now(UTC)
        state = db.get(RiskControlState, scope_key)
        previous_enabled = bool(state.emergency_stop_enabled) if state is not None else False
        if state is None:
            state = RiskControlState(
                scope=scope_key,
                tenant_id=tenant_id,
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
            tenant_id=tenant_id,
            scope=scope_key,
            control_name=self.CONTROL_NAME,
            previous_enabled=previous_enabled,
            enabled=bool(enabled),
            reason=normalized_reason,
            changed_by=normalized_actor[:128],
            created_at=now,
        )
        db.add(state)
        db.add(event)

        # Also update legacy global row for tenant "local" for backward compatibility
        if tenant_id == "local":
            legacy_state = db.get(RiskControlState, "global")
            if legacy_state is None:
                legacy_state = RiskControlState(
                    scope="global",
                    tenant_id="local",
                    emergency_stop_enabled=bool(enabled),
                    reason=normalized_reason,
                    changed_by=normalized_actor[:128],
                    activated_at=now if enabled else None,
                    changed_at=now,
                )
                db.add(legacy_state)
            else:
                legacy_state.emergency_stop_enabled = bool(enabled)
                legacy_state.reason = normalized_reason
                legacy_state.changed_by = normalized_actor[:128]
                legacy_state.changed_at = now
                if enabled and not previous_enabled:
                    legacy_state.activated_at = now

        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        db.refresh(state)
        return self._serialize_state(state, scope_key, tenant_id)

    def entry_block_reason(self, db: Session, action: str, scope: TenantScope | PlatformScope) -> str | None:
        if action.upper() != "BUY":
            return None
        scope_key = self._get_scope_key(scope)
        state = db.get(RiskControlState, scope_key)
        if state is None:
            # Fallback to legacy global row for tenant "local"
            if self._get_tenant_id(scope) == "local":
                legacy_state = db.get(RiskControlState, "global")
                if legacy_state is not None and legacy_state.emergency_stop_enabled:
                    return f"Risk block: emergency entry halt is active. Reason: {legacy_state.reason}"
            return None
        if not state.emergency_stop_enabled:
            return None
        return f"Risk block: emergency entry halt is active. Reason: {state.reason}"

    def list_events(self, db: Session, scope: TenantScope | PlatformScope, limit: int = 50) -> list[dict[str, Any]]:
        scope_key = self._get_scope_key(scope)
        tenant_id = self._get_tenant_id(scope)
        events = db.scalars(
            select(RiskControlEvent)
            .where(RiskControlEvent.scope == scope_key, RiskControlEvent.tenant_id == tenant_id)
            .order_by(desc(RiskControlEvent.created_at), desc(RiskControlEvent.id))
            .limit(max(1, min(int(limit), 500)))
        ).all()
        return [
            {
                "id": event.id,
                "scope": event.scope,
                "tenant_id": event.tenant_id,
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
    def _serialize_state(state: RiskControlState, scope_key: str, tenant_id: str) -> dict[str, Any]:
        return {
            "scope": scope_key,
            "tenant_id": tenant_id,
            "enabled": state.emergency_stop_enabled,
            "reason": state.reason,
            "changed_by": state.changed_by,
            "activated_at": state.activated_at.isoformat() if state.activated_at else None,
            "changed_at": state.changed_at.isoformat(),
            "blocks": ["BUY"],
            "exits_allowed": True,
        }
