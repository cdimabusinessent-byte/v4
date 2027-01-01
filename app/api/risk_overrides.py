"""Risk override endpoints for advanced traders."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.entitlements import PlanRequired, SubscriptionInactive
from app.services.entitlements import require_advanced_customization
from app.services.risk_overrides import RISK_FIELDS, RiskOverrideService
from app.services.tenancy import CurrentPrincipal, TenantScope


class RiskOverrideUpdateRequest(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)
    updated_by: str | None = None


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, PlanRequired):
        return HTTPException(status_code=402, detail={"code": "PLAN_REQUIRED", "message": str(exc)})
    if isinstance(exc, SubscriptionInactive):
        return HTTPException(status_code=403, detail={"code": "SUBSCRIPTION_INACTIVE", "message": str(exc)})
    message = str(exc)
    if "not found" in message.casefold():
        return HTTPException(status_code=404, detail=message)
    return HTTPException(status_code=400, detail=message)


def build_risk_overrides_router(
    *,
    operator_dependency: Callable,
    write_dependency: Callable,
    database_dependency: Callable,
    service_factory: Callable = RiskOverrideService,
) -> APIRouter:
    router = APIRouter(prefix="/api/risk-overrides", tags=["risk-overrides"])

    def _scope(request: Request, principal: CurrentPrincipal) -> TenantScope:
        return TenantScope(
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_public_id=principal.user_public_id,
            session_id=principal.session_id,
            role=principal.role,
            request_id=getattr(request.state, "request_id", None),
        )

    @router.get("/{profile_id}")
    def get_override(
        profile_id: int,
        request: Request,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        try:
            require_advanced_customization(db, scope)
            override = service_factory().get_profile_override(db, scope, profile_id)
        except Exception as exc:
            raise _http_error(exc)
        return {"profile_id": profile_id, "override": override}

    @router.put("/{profile_id}")
    def update_override(
        profile_id: int,
        payload: RiskOverrideUpdateRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        data = dict(payload.overrides or {})
        if payload.updated_by is not None:
            data["updated_by"] = payload.updated_by
        try:
            result = service_factory().update_profile_overrides(db, scope, profile_id, data)
        except Exception as exc:
            raise _http_error(exc)
        return {"profile_id": profile_id, "override": result}

    @router.delete("/{profile_id}")
    def reset_override(
        profile_id: int,
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        try:
            service_factory().reset_profile_overrides(db, scope, profile_id)
        except Exception as exc:
            raise _http_error(exc)
        return {"profile_id": profile_id, "reset": True}

    return router
