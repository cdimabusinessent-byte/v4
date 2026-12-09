from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import (
    enforce_write_access,
    get_trading_service,
    require_current_principal,
    require_platform_access,
    require_platform_write,
)
from app.database import get_db
from app.schemas import ResearchIngestRequest, StrategyLifecycleTransitionRequest, StrategyScorecardCreateRequest
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle
from app.services.trading import TradingService
from app.services.tenancy import CurrentPrincipal, PlatformScope


def build_strategies_router(
    *,
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["strategies"])

    @router.get("/api/strategies/governance")
    async def strategy_governance(
        request: Request,
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        return {
            "lifecycle_stages": [stage.value for stage in StrategyLifecycle],
            "items": service.list_strategies(db),
        }

    @router.post("/api/strategies/{strategy_id}/scorecards")
    async def create_strategy_scorecard(
        strategy_id: str,
        payload: StrategyScorecardCreateRequest,
        request: Request,
        platform_scope: PlatformScope = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        try:
            scorecard = service.record_scorecard(
                db,
                strategy_id=strategy_id,
                evaluation_stage=StrategyLifecycle(payload.evaluation_stage.strip().upper()),
                strategy_returns=payload.strategy_returns,
                portfolio_returns=payload.portfolio_returns,
                candidate_weight=payload.candidate_weight,
                turnover=payload.turnover,
                transaction_costs=payload.transaction_costs,
                periods_per_year=payload.periods_per_year,
                metadata=payload.metadata,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"scorecard": scorecard}

    @router.post("/api/strategies/{strategy_id}/research-ingest")
    async def ingest_strategy_research(
        strategy_id: str,
        payload: ResearchIngestRequest,
        request: Request,
        platform_scope: PlatformScope = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
            try:
                result = await trading_service.run_backtest(
                    history_limit=payload.history_limit,
                    initial_balance=payload.initial_balance,
                    market_data_symbol=payload.market_data_symbol,
                )
                return request.app.state.research_validation.ingest(
                    db,
                    principal.scope,
                    strategy_id=strategy_id,
                    stage=StrategyLifecycle(payload.evaluation_stage.strip().upper()),
                    backtest_result=result,
                    portfolio_returns=payload.portfolio_returns,
                )
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/strategies/{strategy_id}/lifecycle")
    async def transition_strategy_lifecycle(
        strategy_id: str,
        payload: StrategyLifecycleTransitionRequest,
        request: Request,
        platform_scope: PlatformScope = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        try:
            item = service.transition(
                db,
                strategy_id=strategy_id,
                target=StrategyLifecycle(payload.target_stage.strip().upper()),
                reason=payload.reason,
            )
            if hasattr(trading_service, "apply_strategy_governance"):
                trading_service.apply_strategy_governance(service.active_strategy_ids(db))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": item}

    return router
