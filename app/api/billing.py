from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, Request

from app.services.plans import public_plan_payload, tenant_plan_payload


def build_billing_router(
    *,
    operator_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    """Plan and membership endpoints.

    ``/api/plans`` is public: it is the pricing page data and contains only
    catalog values. ``/api/billing/plan`` is tenant-scoped and returns the
    stored snapshot, so the browser never derives a feature list by itself.
    """
    router = APIRouter(tags=["billing"])

    @router.get("/api/plans")
    async def list_plans() -> dict[str, Any]:
        return {"schema_version": "1.0", "plans": public_plan_payload()}

    @router.get("/api/billing/plan")
    async def current_plan(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        tenant_id = request.state.principal.tenant_id
        payload = tenant_plan_payload(db, tenant_id)
        return {"schema_version": "1.0", **payload}

    return router
