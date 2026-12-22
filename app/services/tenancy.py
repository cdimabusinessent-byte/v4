from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.models import TenantAuditEvent, TenantEntitlement, TenantMembership


@dataclass(frozen=True, slots=True)
class TenantScope:
    tenant_id: str
    actor_user_id: int | None = None
    actor_public_id: str | None = None
    session_id: int | None = None
    role: str = "OWNER"
    request_id: str | None = None

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("A tenant scope is required.")


@dataclass(frozen=True, slots=True)
class PlatformScope:
    """Platform-wide scope for platform administrators only."""
    actor_user_id: int
    actor_public_id: str
    session_id: int
    request_id: str | None = None
    reason: str = "platform_operation"

    @property
    def tenant_id(self) -> str:
        return "platform"


@dataclass(frozen=True, slots=True)
class CurrentPrincipal:
    user_id: int
    user_public_id: str
    tenant_id: str
    role: str
    session_id: int
    email: str
    display_name: str
    request_id: str | None = None
    auth_via_api_key: bool = False
    api_key_scopes: frozenset[str] = frozenset()

    @property
    def scope(self) -> TenantScope:
        return TenantScope(
            tenant_id=self.tenant_id,
            actor_user_id=self.user_id,
            actor_public_id=self.user_public_id,
            session_id=self.session_id,
            role=self.role,
            request_id=self.request_id,
        )


def set_database_tenant(db: Session, tenant_id: str) -> None:
    """Set the transaction-local PostgreSQL RLS tenant without leaking across pooled connections."""
    db.info["tenant_id"] = tenant_id
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": tenant_id})


@event.listens_for(Session, "after_begin")
def _restore_database_tenant(session: Session, transaction: Any, connection: Any) -> None:
    """Reapply the tenant GUC whenever a new transaction starts.

    ``set_config(..., true)`` is transaction-local. A service method that commits
    in the middle of a larger operation therefore clears the GUC. Reapplying it
    from ``session.info`` keeps every subsequent statement tenant-scoped and
    prevents post-commit reads from silently seeing zero rows under RLS.
    """
    tenant_id = session.info.get("tenant_id")
    if not tenant_id or connection.dialect.name != "postgresql":
        return
    connection.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
        {"tenant_id": tenant_id},
    )


@event.listens_for(Session, "before_flush")
def _stamp_tenant_rows(session: Session, flush_context: Any, instances: Any) -> None:
    tenant_id = session.info.get("tenant_id")
    if not tenant_id:
        return
    for row in session.new:
        if hasattr(row, "tenant_id") and getattr(row, "tenant_id", None) in {None, "", "local"}:
            setattr(row, "tenant_id", tenant_id)


def require_active_membership(db: Session, *, tenant_id: str, user_id: int) -> TenantMembership:
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user_id,
            TenantMembership.status == "ACTIVE",
        )
    )
    if membership is None:
        raise ValueError("Active tenant membership is required.")
    return membership


def require_entitlement(db: Session, scope: TenantScope, *, capability: str) -> TenantEntitlement | None:
    entitlement = db.get(TenantEntitlement, scope.tenant_id)
    if entitlement is None:
        # Missing entitlement means the tenant predates entitlements (for
        # example the local desktop tenant). Do not block, matching the
        # behaviour of require_live_execution and the other slot guards.
        return None
    if capability == "live_execution" and not entitlement.live_execution_allowed:
        raise PermissionError("The tenant plan does not permit live execution.")
    return entitlement


def require_profile_slot(db: Session, scope: TenantScope) -> None:
    """Block creating a profile when the tenant is at its profile limit.

    A missing entitlement row means the tenant predates entitlements (the
    local desktop tenant); it is not blocked, matching the old behaviour.
    """
    entitlement = db.get(TenantEntitlement, scope.tenant_id)
    if entitlement is None:
        return
    from app.models import Mt5Profile

    count = len(db.scalars(select(Mt5Profile.id).where(Mt5Profile.tenant_id == scope.tenant_id)).all())
    if count >= entitlement.max_profiles:
        raise PermissionError("MT5 profile quota reached for this tenant.")


def require_worker_slot(db: Session, scope: TenantScope, profile_id: int) -> None:
    """Block a new worker lease when the tenant is at its worker limit."""
    entitlement = db.get(TenantEntitlement, scope.tenant_id)
    if entitlement is None:
        return
    from datetime import UTC, datetime

    from app.models import Mt5WorkerLease

    now = datetime.now(UTC)
    active = db.scalars(
        select(Mt5WorkerLease).where(
            Mt5WorkerLease.tenant_id == scope.tenant_id,
            Mt5WorkerLease.expires_at > now,
        )
    ).all()
    existing = next((item for item in active if item.profile_id == profile_id), None)
    if existing is None and len(active) >= entitlement.max_active_workers:
        raise PermissionError("Active worker quota reached for this tenant.")



# MT5 reports the account kind as one number: 0 demo, 1 contest, 2 real.
# The free (PAPER) plan may use demo accounts only (TODO item 18).
MT5_TRADE_MODE_DEMO = 0
MT5_TRADE_MODE_CONTEST = 1
MT5_TRADE_MODE_REAL = 2


def trade_mode_label(mode: int | None) -> str:
    """Return a plain name for an MT5 account kind number."""
    if mode == MT5_TRADE_MODE_DEMO:
        return "demo"
    if mode == MT5_TRADE_MODE_CONTEST:
        return "contest"
    if mode == MT5_TRADE_MODE_REAL:
        return "real"
    return "unknown"


def require_verified_demo_account(
    db: Session, tenant_id: str, profile: Any, account: dict[str, Any] | None
) -> None:
    """Block a non-demo account for a tenant without live execution.

    The account facts must come from the terminal login (`account` is the
    MT5 account info dict), never from a form field. A tenant with live
    execution in its plan is never blocked here. A tenant with no
    entitlement row predates entitlements and is not blocked.
    """
    entitlement = db.get(TenantEntitlement, tenant_id)
    if entitlement is None or entitlement.live_execution_allowed:
        return
    mode = (account or {}).get("trade_mode")
    login = (account or {}).get("login")
    server = (account or {}).get("server")
    if mode is None or login is None or not server:
        raise PermissionError("The MT5 account kind is not proven. The free plan allows demo accounts only.")
    try:
        mode_number = int(mode)
    except (TypeError, ValueError):
        mode_number = -1
    if mode_number != MT5_TRADE_MODE_DEMO:
        raise PermissionError("The free plan allows demo accounts only.")
    if int(profile.login) != int(login) or str(profile.server).strip() != str(server).strip():
        raise PermissionError("The MT5 account login or server does not match this profile. The free plan allows demo accounts only.")
def require_live_execution(db: Session, tenant_id: str) -> None:
    """Block live execution for a tenant whose plan does not allow it.

    A missing entitlement row means the tenant predates entitlements, so it
    is not blocked. This keeps the local desktop tenant working.
    """
    entitlement = db.get(TenantEntitlement, tenant_id)
    if entitlement is not None and not entitlement.live_execution_allowed:
        raise PermissionError("The tenant plan does not permit live execution.")


def record_tenant_audit(
    db: Session,
    scope: TenantScope,
    *,
    action: str,
    resource_type: str,
    resource_id: str | int | None = None,
    result: str = "SUCCESS",
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> TenantAuditEvent:
    safe_details = {key: value for key, value in (details or {}).items() if key not in {"password", "token", "ciphertext", "credentials"}}
    event = TenantAuditEvent(
        tenant_id=scope.tenant_id,
        actor_user_id=scope.actor_user_id,
        session_id=scope.session_id,
        action=action[:80],
        resource_type=resource_type[:80],
        resource_id=str(resource_id)[:80] if resource_id is not None else None,
        result=result[:20],
        request_id=(scope.request_id or "")[:80] or None,
        details_json=json.dumps(safe_details, sort_keys=True, default=str),
        created_at=datetime.now(UTC),
    )
    db.add(event)
    if commit:
        db.commit()
        db.refresh(event)
    return event
