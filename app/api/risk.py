from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.dependencies import enforce_write_access
from app.database import get_db
from app.schemas import EmergencyStopUpdateRequest


def build_risk_router(
    *,
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["risk"])

    @router.get("/api/risk/emergency-stop")
    async def get_emergency_stop(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: Any = request.app.state.emergency_stop
        return {"state": service.get_state(db), "events": service.list_events(db, limit=limit)}

    @router.post("/api/risk/emergency-stop")
    async def set_emergency_stop(
        payload: EmergencyStopUpdateRequest,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: Any = request.app.state.emergency_stop
        client_host = request.client.host if request.client else "unknown"
        actor = f"platform-operator@{client_host}"
        try:
            state = service.set_state(db, enabled=payload.enabled, reason=payload.reason, changed_by=actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state, "message": "Emergency entry halt updated; position-reducing exits remain allowed."}

    @router.post("/api/settings/pro-analysis-overlap")
    async def set_pro_analysis_overlap(
        request: Request,
        _: None = Depends(write_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=400, detail="'enabled' must be boolean.")
        request.app.state.settings.pro_analysis_execution_disable_overlap = not enabled
        request.app.state.bot_state["pro_analysis_overlap_enabled"] = enabled
        return {
            "overlap_enabled": enabled,
            "message": (
                "London/New York overlap execution enabled."
                if enabled
                else "London/New York overlap execution disabled."
            ),
        }

    return router
