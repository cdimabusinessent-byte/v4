from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.dependencies import get_trading_service, require_platform_write
from app.database import get_db


def build_risk_router(
    *,
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["risk"])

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
