"""Strategy config endpoints (TODO item 14, Step 8).

Two tracks per tenant:

* ``beacon_default`` - the tenant's live strategy set. One active row,
  locked: the API lists it but never edits, deactivates, or deletes it.
* ``user_paper`` - user strategy configs for the paper ledger. Each holds
  exactly one catalog strategy. Many may be saved, but only one is active
  at a time: activating a second one switches the first off at once, and
  the response names both so the page can say so in plain words.

Reads need a signed-in principal. Writes need CSRF (``require_csrf``).
Every row is scoped to the caller's tenant; a config from another tenant
reads as not found.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.domain.strategy.engine import strategy_catalog_names
from app.services.strategy_configs import StrategyConfigError, StrategyConfigService
from app.services.tenant_scorecards import TenantScorecardError, TenantScorecardService
from app.services.tenancy import CurrentPrincipal
from app.services.credits import bucket_row, consume_credits, cost_for, require_credits


class StrategyConfigCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    strategy_names: list[str] = Field(min_length=1, max_length=20)
    parameters: dict[str, Any] | None = None
    active: bool = True


class StrategyConfigUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    strategy_names: list[str] | None = Field(default=None, min_length=1, max_length=20)
    parameters: dict[str, Any] | None = None


def _error(exc: StrategyConfigError) -> HTTPException:
    message = str(exc)
    if "not found" in message.casefold():
        return HTTPException(status_code=404, detail=message)
    if "locked" in message.casefold():
        return HTTPException(status_code=403, detail=message)
    return HTTPException(status_code=400, detail=message)


def build_strategy_configs_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    service_dependency: Callable[..., Any],
    scorecard_service_dependency: Callable[..., Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/strategy-configs", tags=["strategy-configs"])

    def scorecards(request: Any = None) -> TenantScorecardService:
        if scorecard_service_dependency is None or request is None:
            return TenantScorecardService()
        try:
            return scorecard_service_dependency(request)
        except TypeError:
            return scorecard_service_dependency()

    def _active_paper_id(service: StrategyConfigService, db: Session, scope: Any) -> int | None:
        active = service.get_active_user_paper_config(db, scope)
        return active.id if active is not None else None

    def _switch_message(service: StrategyConfigService, db: Session, scope: Any, switched_off_id: int | None) -> str:
        active = service.get_active_user_paper_config(db, scope)
        if active is None:
            return "No user paper strategy is active."
        message = f"{active.name} is now active."
        if switched_off_id is not None and switched_off_id != active.id:
            try:
                previous = service.get_config(db, scope, switched_off_id)
            except StrategyConfigError:
                previous = None
            if previous is not None:
                message += f" {previous.name} is saved but not active."
        return message

    @router.get("")
    async def list_strategy_configs(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        service.ensure_beacon_default(db, scope)
        active = service.get_active_user_paper_config(db, scope)
        return {
            "configs": service.list_configs(db, scope),
            "active_user_paper_id": active.id if active is not None else None,
            "catalog": strategy_catalog_names(),
        }

    @router.post("/draft")
    async def draft_strategy_config(
        payload: dict[str, Any],
        principal: CurrentPrincipal = Depends(write_dependency),
    ) -> dict[str, Any]:
        from app.services.strategy_draft import draft_paper_strategy

        try:
            return draft_paper_strategy(str(payload.get("text", "")))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("")
    async def create_strategy_config(
        payload: StrategyConfigCreateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        previous_active_id = _active_paper_id(service, db, scope)
        try:
            config = service.create_user_paper_config(
                db,
                scope,
                name=payload.name,
                strategy_names=payload.strategy_names,
                parameters=payload.parameters,
                active=payload.active,
            )
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        switched_off_id = previous_active_id if payload.active and previous_active_id != config["id"] else None
        return {
            "config": config,
            "switched_off_id": switched_off_id,
            "message": _switch_message(service, db, scope, switched_off_id) if payload.active else "Saved. It is not active.",
        }

    @router.patch("/{config_id}")
    async def update_strategy_config(
        config_id: int,
        payload: StrategyConfigUpdateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        fields = payload.model_fields_set
        try:
            config = service.update_user_paper_config(
                db,
                scope,
                config_id,
                name=payload.name if "name" in fields else None,
                strategy_names=payload.strategy_names if "strategy_names" in fields else None,
                parameters=payload.parameters if "parameters" in fields else None,
            )
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {"config": config}

    @router.post("/{config_id}/activate")
    async def activate_strategy_config(
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        previous_active_id = _active_paper_id(service, db, scope)
        try:
            config = service.set_user_config_active(db, scope, config_id, active=True)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        switched_off_id = previous_active_id if previous_active_id != config["id"] else None
        return {
            "config": config,
            "switched_off_id": switched_off_id,
            "message": _switch_message(service, db, scope, switched_off_id),
        }

    @router.post("/{config_id}/deactivate")
    async def deactivate_strategy_config(
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            config = service.set_user_config_active(db, scope, config_id, active=False)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {"config": config, "message": "No user paper strategy is active."}

    @router.delete("/{config_id}")
    async def delete_strategy_config(
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            service.delete_user_paper_config(db, scope, config_id)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {"deleted": True, "id": config_id}

    @router.get("/scorecards")
    async def list_scorecards(
        request: Request,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"scorecards": scorecards(request).list_scorecards(db, principal.scope)}

    @router.get("/{config_id}/scorecard")
    async def get_scorecard(
        request: Request,
        config_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        view_credit = cost_for("strategy_scorecard_view")
        if bucket_row(db, principal.scope, view_credit.bucket) is not None:
            require_credits(db, principal.scope, view_credit.bucket, view_credit.cost)
        try:
            result = {"scorecard": scorecards(request).get_scorecard(db, principal.scope, config_id)}
        except TenantScorecardError as exc:
            raise _error(exc) from exc
        if bucket_row(db, principal.scope, view_credit.bucket) is not None:
            consume_credits(db, principal.scope, view_credit.bucket, view_credit.cost, "strategy_scorecard_view")
        return result

    @router.post("/{config_id}/scorecard/refresh")
    async def refresh_scorecard(
        request: Request,
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            return {"scorecard": scorecards(request).refresh_scorecard(db, principal.scope, config_id)}
        except TenantScorecardError as exc:
            raise _error(exc) from exc

    return router
