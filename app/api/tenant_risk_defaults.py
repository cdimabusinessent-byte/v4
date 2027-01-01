"""Tenant-level risk default endpoints for advanced traders."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.risk_overrides import _http_error, _scope
from app.services.entitlements import require_advanced_customization
from app.services.risk_overrides import RiskOverrideService
from app.services.tenancy import CurrentPrincipal


class TenantRiskDefaultsUpdateRequest(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)
    updated_by: str | None = None


def build_tenant_risk_defaults_router(
    *,
    operator_dependency: Callable,
    write_dependency: Callable,
    database_dependency: Callable,
    service_factory: Callable = RiskOverrideService,
) -> APIRouter:
    router = APIRouter(prefix="/api/tenant-risk-defaults", tags=["tenant-risk-defaults"])

    @router.get("")
    def get_defaults(
        request: Request,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        try:
            require_advanced_customization(db, scope)
            override = service_factory().get_tenant_risk_defaults(db, scope)
        except Exception as exc:
            raise _http_error(exc)
        return {"override": override}

    @router.put("")
    def update_defaults(
        payload: TenantRiskDefaultsUpdateRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        data = dict(payload.overrides or {})
        if payload.updated_by is not None:
            data["updated_by"] = payload.updated_by
        try:
            result = service_factory().update_tenant_risk_defaults(db, scope, data)
        except Exception as exc:
            raise _http_error(exc)
        return {"override": result}

    @router.delete("")
    def reset_defaults(
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request, principal)
        try:
            service_factory().reset_tenant_risk_defaults(db, scope)
        except Exception as exc:
            raise _http_error(exc)
        return {"reset": True}

    return router