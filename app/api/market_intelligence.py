from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import enforce_write_access, get_db, get_trading_service, require_current_principal, require_csrf, require_write_role
from app.schemas import ProAnalysisExecuteRequest, ProAnalysisRequest
from app.domain.analysis import ProfessionalAnalysisService
from app.services.macro_data import MacroDataService
from app.services.tenancy import CurrentPrincipal


def build_market_intelligence_router(
    *,
    write_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["market_intelligence"])

    @router.post("/api/analysis/pro")
    async def run_professional_analysis(
        payload: ProAnalysisRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
        trading_service: Any = Depends(trading_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        macro_snapshot = MacroDataService(settings).latest(db)
        service = ProfessionalAnalysisService(
            settings, trading_service.mt5, trading_service.strategy_engine, macro_snapshot=macro_snapshot
        )
        try:
            return await service.generate_report(
                symbols=payload.symbols,
                account_size=payload.account_size,
                risk_tolerance=payload.risk_tolerance,
                trading_style=payload.trading_style,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/analysis/pro/execute")
    async def execute_professional_analysis(
        payload: ProAnalysisExecuteRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(require_write_role),
        db: Session = Depends(get_db),
        trading_service: Any = Depends(trading_dependency),
    ) -> dict[str, Any]:
        try:
            return await trading_service.run_professional_analysis_execution(
                db,
                symbol=payload.symbol,
                account_size=payload.account_size,
                risk_tolerance=payload.risk_tolerance,
                trading_style=payload.trading_style,
                scope=principal.scope,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
