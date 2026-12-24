from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import (
    require_current_principal,
    require_platform_access,
    require_platform_write,
    require_scoped_write,
)
from app.services.entitlements import require_feature
from app.services.tenancy import CurrentPrincipal, PlatformScope


def build_operations_router(*, database_dependency: Callable[..., Any]) -> APIRouter:
    router = APIRouter(prefix="/api/operations", tags=["operations"])

    @router.get("/events")
    async def events(request: Request, principal: CurrentPrincipal = Depends(require_current_principal), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return {"items": request.app.state.operations.list_events(db, principal.scope)}

    @router.post("/events")
    async def create_event(payload: dict[str, Any], request: Request, principal: CurrentPrincipal = Depends(require_scoped_write("operations.write")), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            event = request.app.state.operations.record_event(db, principal.scope, category=str(payload.get("category", "GENERAL")), severity=str(payload.get("severity", "INFO")), message=str(payload.get("message", "")), details=payload.get("details") if isinstance(payload.get("details"), dict) else {}, actor=f"tenant-operator@{principal.user_public_id}")
            if event["severity"] in {"WARNING", "ERROR", "CRITICAL"}:
                event["alert"] = await request.app.state.operations.route_alert(
                    db,
                    principal.scope,
                    event_id=event["id"],
                    message=f"[{event['severity']}] {event['category']}: {event['message']}",
                    notifier=request.app.state.telegram_notifier,
                )
            return event
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/events/{event_id}/resolve")
    async def resolve_event(event_id: int, request: Request, principal: CurrentPrincipal = Depends(require_scoped_write("operations.write")), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.resolve_event(db, principal.scope, event_id, f"tenant-operator@{principal.user_public_id}")
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/deployment-evidence")
    async def deployment_evidence(payload: dict[str, Any], request: Request, platform_scope: PlatformScope = Depends(require_platform_write), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.record_deployment_evidence(db, platform_scope, stage=str(payload.get("stage", "")), status=str(payload.get("status", "")), details=payload.get("details") if isinstance(payload.get("details"), dict) else {}, actor="platform-operator")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/alerts")
    async def alerts(request: Request, principal: CurrentPrincipal = Depends(require_current_principal), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return {"items": request.app.state.operations.list_alerts(db, principal.scope)}

    @router.get("/database-readiness")
    async def database_readiness(request: Request, platform_scope: PlatformScope = Depends(require_platform_access), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        production = str(request.app.state.settings.environment).lower() == "production"
        return request.app.state.operations.database_readiness(db, production=production)

    @router.post("/secret-rotations")
    async def secret_rotation(payload: dict[str, Any], request: Request, platform_scope: PlatformScope = Depends(require_platform_write), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.record_secret_rotation(
                db, platform_scope,
                secret_name=str(payload.get("secret_name", "")),
                previous_fingerprint=str(payload.get("previous_fingerprint", "")),
                new_fingerprint=str(payload.get("new_fingerprint", "")),
                evidence_reference=str(payload.get("evidence_reference", "")),
                actor="platform-operator",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/plan-features/ops-evidence")
    async def ops_evidence_feature(principal: CurrentPrincipal = Depends(require_current_principal), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        require_feature(db, principal.scope, "ops.evidence")
        return {"feature": "ops.evidence", "allowed": True}

    @router.get("/plan-features/support-priority")
    async def support_priority_feature(principal: CurrentPrincipal = Depends(require_current_principal), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        require_feature(db, principal.scope, "support.priority")
        return {"feature": "support.priority", "allowed": True}

    @router.get("/plan-features/branding")
    async def branding_feature(principal: CurrentPrincipal = Depends(require_current_principal), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        require_feature(db, principal.scope, "branding")
        return {"feature": "branding", "allowed": True}

    return router