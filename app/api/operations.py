from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session


def build_operations_router(*, operator_dependency: Callable[..., Any], write_dependency: Callable[..., Any], database_dependency: Callable[..., Any]) -> APIRouter:
    router = APIRouter(prefix="/api/operations", tags=["operations"])

    @router.get("/events")
    async def events(request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return {"items": request.app.state.operations.list_events(db)}

    @router.post("/events")
    async def create_event(payload: dict[str, Any], request: Request, _: None = Depends(write_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            event = request.app.state.operations.record_event(db, category=str(payload.get("category", "GENERAL")), severity=str(payload.get("severity", "INFO")), message=str(payload.get("message", "")), details=payload.get("details") if isinstance(payload.get("details"), dict) else {}, actor="platform-operator")
            if event["severity"] in {"WARNING", "ERROR", "CRITICAL"}:
                event["alert"] = await request.app.state.operations.route_alert(
                    db,
                    event_id=event["id"],
                    message=f"[{event['severity']}] {event['category']}: {event['message']}",
                    notifier=request.app.state.telegram_notifier,
                )
            return event
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/events/{event_id}/resolve")
    async def resolve_event(event_id: int, request: Request, _: None = Depends(write_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.resolve_event(db, event_id, "platform-operator")
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/deployment-evidence")
    async def deployment_evidence(payload: dict[str, Any], request: Request, _: None = Depends(write_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.record_deployment_evidence(db, stage=str(payload.get("stage", "")), status=str(payload.get("status", "")), details=payload.get("details") if isinstance(payload.get("details"), dict) else {}, actor="platform-operator")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/alerts")
    async def alerts(request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return {"items": request.app.state.operations.list_alerts(db)}

    @router.get("/database-readiness")
    async def database_readiness(request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        production = str(request.app.state.settings.environment).lower() == "production"
        return request.app.state.operations.database_readiness(db, production=production)

    @router.post("/secret-rotations")
    async def secret_rotation(payload: dict[str, Any], request: Request, _: None = Depends(write_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        try:
            return request.app.state.operations.record_secret_rotation(
                db,
                secret_name=str(payload.get("secret_name", "")),
                previous_fingerprint=str(payload.get("previous_fingerprint", "")),
                new_fingerprint=str(payload.get("new_fingerprint", "")),
                evidence_reference=str(payload.get("evidence_reference", "")),
                actor="platform-operator",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
