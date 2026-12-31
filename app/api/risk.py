from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.dependencies import get_trading_service, require_platform_write
from app.database import get_db
from app.services.risk_stress import build_stress_test
from app.services.tenancy import set_database_tenant


def build_risk_router(
    *,
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
    operator_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["risk"])

    @router.get("/api/risk/stress-test")
    async def risk_stress_test(
        move_pct: float = Query(1.0),
        symbol: str | None = Query(None, max_length=32),
        principal: Any = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = principal.scope.tenant_id
        set_database_tenant(db, tenant_id)
        try:
            return build_stress_test(db, tenant_id, move_pct=move_pct, symbol=symbol)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/settings/pro-analysis-overlap")
    async def set_pro_analysis_overlap(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: Any = Depends(trading_dependency),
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
