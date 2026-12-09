from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PositionManagementState, Trade
from app.services.trading import TradingService
from app.services.tenancy import CurrentPrincipal, TenantScope
from app.api.dependencies import require_csrf


class PositionManagementRequest(BaseModel):
    broker_tickets: list[str] = Field(min_length=1)
    reason: str = Field(min_length=3, max_length=500)


def build_positions_router(*, write_dependency: Callable[..., Any], database_dependency: Callable[..., Any], trading_dependency: Callable[..., Any]) -> APIRouter:
    router = APIRouter(prefix="/api/positions", tags=["positions"])

    @router.post("/manage")
    async def manage_positions(
        payload: PositionManagementRequest, 
        request: Request, 
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(database_dependency), 
        trading_service: TradingService = Depends(trading_dependency)
    ) -> dict[str, object]:
        # Filter by tenant_id to prevent IDOR
        tenant_scope = principal.scope
        states = db.scalars(
            select(PositionManagementState).where(
                PositionManagementState.stage != "CLOSED",
                PositionManagementState.tenant_id == tenant_scope.tenant_id
            )
        ).all()
        trade_ids = [state.entry_trade_id for state in states]
        trades = {row.id: row for row in db.scalars(
            select(Trade).where(
                Trade.id.in_(trade_ids),
                Trade.tenant_id == tenant_scope.tenant_id
            )
        ).all()} if trade_ids else {}
        expected = {
            trades[state.entry_trade_id].broker_position_id or f"DRY-RUN-TRADE-{state.entry_trade_id}"
            for state in states if state.entry_trade_id in trades
        }
        supplied = {item.strip() for item in payload.broker_tickets if item.strip()}
        if supplied != expected:
            raise HTTPException(status_code=409, detail="Exact open broker-ticket scope changed; refresh the blotter before managing positions.")
        actions = await trading_service.manage_open_positions(db, tenant_scope)
        audit = request.app.state.operations.record_event(
            db,
            category="POSITION_MANAGEMENT",
            severity="INFO",
            message=payload.reason,
            details={"broker_tickets": sorted(supplied), "action_count": len(actions)},
            actor=getattr(getattr(request.state, "principal", None), "user_public_id", "authenticated-user"),
            tenant_id=tenant_scope.tenant_id,
        )
        return {"actions": actions, "count": len(actions), "broker_tickets": sorted(supplied), "audit_event_id": audit["id"]}

    return router
