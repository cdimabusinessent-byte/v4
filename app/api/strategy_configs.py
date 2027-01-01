"""Strategy config endpoints (TODO item 14, Step 8; user live Phase 4).

Three tracks per tenant:

* ``beacon_default`` - the tenant's live strategy set. One active row,
  locked: the API lists it but never edits, deactivates, or deletes it.
* ``user_paper`` - user strategy configs for the paper ledger. Each holds
  exactly one catalog strategy. Many may be saved, but only one is active
  at a time: activating a second one switches the first off at once, and
  the response names both so the page can say so in plain words.
* ``user_live`` - paid-only user strategy configs for an MT5 profile. Each
  holds one catalog strategy and binds to one verified tenant profile when
  activated. Create, update and activate need ``exec.live``; deactivate and
  delete always stay open. Plan refusals return 402 ``PLAN_REQUIRED``.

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


class UserLiveConfigCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    strategy_names: list[str] = Field(min_length=1, max_length=20)
    parameters: dict[str, Any] | None = None


class UserLiveConfigActivateRequest(BaseModel):
    profile_id: int = Field(gt=0)


def _account_label(trade_mode_label: str | None) -> str:
    label = str(trade_mode_label or "").strip().lower()
    if label == "demo":
        return "demo account"
    if label == "real":
        return "real funds"
    if label:
        return f"{label} account"
    return "account"


def _live_config_brief(config: dict[str, Any], profile: dict[str, Any] | None) -> dict[str, Any]:
    payload = dict(config)
    payload["profile"] = profile
    payload["profile_label"] = profile.get("label") if profile else None
    payload["profile_trade_mode_label"] = profile.get("verified_trade_mode_label") if profile else None
    return payload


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
    profile_service_dependency: Callable[..., Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/strategy-configs", tags=["strategy-configs"])

    def _no_profile_service() -> None:
        return None

    profile_dep = profile_service_dependency or _no_profile_service

    def _profiles(db: Session, scope: Any, profile_service: Any) -> list[dict[str, Any]]:
        if profile_service is None or not hasattr(profile_service, "list_profiles"):
            return []
        try:
            return profile_service.list_profiles(db, scope)
        except Exception:
            return []

    def _profiles_by_id(profiles: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        return {int(item["id"]): item for item in profiles if item.get("id") is not None}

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

    @router.get("/live")
    async def list_user_live_configs(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
        profile_service: Any = Depends(profile_dep),
    ) -> dict[str, Any]:
        from app.models import TenantEntitlement
        from app.services.plans import has_feature
        from app.services.tenancy import set_database_tenant

        scope = principal.scope
        service.ensure_beacon_default(db, scope)
        profiles = _profiles(db, scope, profile_service)
        profiles_by_id = _profiles_by_id(profiles)
        rows = [row for row in service.list_configs(db, scope) if row["track"] == "user_live"]
        set_database_tenant(db, scope.tenant_id)
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        live_allowed = bool(
            entitlement is not None
            and str(entitlement.status or "ACTIVE").upper() == "ACTIVE"
            and entitlement.live_execution_allowed
            and has_feature(entitlement, "exec.live")
        )
        return {
            "configs": [
                _live_config_brief(row, profiles_by_id.get(int(row["mt5_profile_id"])) if row.get("mt5_profile_id") else None)
                for row in rows
            ],
            "profiles": profiles,
            "live_allowed": live_allowed,
        }

    @router.post("/live")
    async def create_user_live_config(
        payload: UserLiveConfigCreateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            config = service.create_user_live_config(
                db,
                scope,
                name=payload.name,
                strategy_names=payload.strategy_names,
                parameters=payload.parameters,
            )
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {
            "config": config,
            "message": "Saved. Activate it on an MT5 profile when you are ready.",
        }

    @router.patch("/live/{config_id}")
    async def update_user_live_config(
        config_id: int,
        payload: StrategyConfigUpdateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        fields = payload.model_fields_set
        try:
            config = service.update_user_live_config(
                db,
                scope,
                config_id,
                name=payload.name if "name" in fields else None,
                strategy_names=payload.strategy_names if "strategy_names" in fields else None,
                parameters=payload.parameters if "parameters" in fields else None,
            )
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {"config": config, "message": "Saved."}

    @router.post("/live/{config_id}/activate")
    async def activate_user_live_config(
        config_id: int,
        payload: UserLiveConfigActivateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
        profile_service: Any = Depends(profile_dep),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            config = service.activate_user_live_config(db, scope, config_id, payload.profile_id)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        profile = None
        if profile_service is not None and hasattr(profile_service, "get_profile"):
            for item in _profiles(db, scope, profile_service):
                if int(item.get("id") or 0) == int(payload.profile_id):
                    profile = item
                    break
        enriched = _live_config_brief(config, profile)
        if profile is not None:
            message = (
                f"Live — your strategy on {profile.get('label', 'MT5 profile')} "
                f"({_account_label(profile.get('verified_trade_mode_label'))}) is now active."
            )
        else:
            message = "Live strategy is now active on the MT5 profile."
        return {"config": enriched, "message": message}

    @router.post("/live/{config_id}/deactivate")
    async def deactivate_user_live_config(
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            config = service.deactivate_user_live_config(db, scope, config_id)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {
            "config": config,
            "message": "Live strategy deactivated. No new live orders use it.",
        }

    @router.delete("/live/{config_id}")
    async def delete_user_live_config(
        config_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: StrategyConfigService = Depends(service_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        try:
            service.delete_user_live_config(db, scope, config_id)
        except StrategyConfigError as exc:
            raise _error(exc) from exc
        return {"deleted": True, "id": config_id}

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

    @router.post("/draft/ai")
    async def draft_strategy_config_with_ai(
        payload: dict[str, Any],
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
    ) -> dict[str, Any]:
        from app.services.strategy_draft import draft_paper_strategy_with_ai

        settings = getattr(request.app.state, "settings", None)
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        try:
            return await draft_paper_strategy_with_ai(str(payload.get("text", "")), settings)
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
