"""Trade-management settings page and API (plan point 5).

The page edits the exit-plan values used when a position opens: the
automatic exit plan switch, break-even at R, partial profit at R and
fraction, trail distance in R, maximum holding time in minutes, the trail
mode, and the trend-break exit. Saves need CSRF.
A saved change updates the running settings at once and is written to disk.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.dashboard import _page_context, templates
from app.services.trading import TradingService
from app.services.trading_settings import (
    TradingSettingsError,
    current_payload,
    save_payload,
)


class TradingSettingsUpdate(BaseModel):
    use_auto_exit_plan: bool = True
    break_even_r: float
    partial_target_r: float
    partial_fraction: float
    trailing_distance_r: float
    maximum_holding_minutes: int
    trailing_mode: str
    trend_break_exit_enabled: bool = False


def build_trading_settings_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
    profile_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["trading-settings"])

    @router.get("/ui/trading-settings", response_class=HTMLResponse, name="ui-trading-settings")
    async def trading_settings_page(
        request: Request,
        _: Any = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        profile_service: Any = Depends(profile_dependency),
    ) -> HTMLResponse:
        context = await _page_context(
            request, db, trading_service, profile_service, "trading-settings"
        )
        context.update({"exit_settings": current_payload(request.app.state.settings)})
        return templates.TemplateResponse(
            request=request, name="pages/trading_settings.html", context=context
        )

    @router.get("/api/trading-settings")
    def get_trading_settings(request: Request, _: Any = Depends(operator_dependency)) -> dict[str, Any]:
        return {"settings": current_payload(request.app.state.settings)}

    @router.post("/api/trading-settings")
    def update_trading_settings(
        payload: TradingSettingsUpdate,
        request: Request,
        _: Any = Depends(write_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        try:
            saved = save_payload(settings, payload.model_dump())
        except TradingSettingsError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # The running services must use the live settings object. An open
        # position keeps the policy saved when it started.
        position_management = getattr(trading_service, "position_management", None)
        if position_management is not None:
            position_management.settings = settings
        mt5_execution = getattr(trading_service, "mt5_execution", None)
        mt5_position_management = getattr(mt5_execution, "position_management", None)
        if mt5_position_management is not None:
            mt5_position_management.settings = settings
        return {
            "settings": saved,
            "message": "Saved. New positions use these values. Open positions keep the values they started with.",
        }

    return router
