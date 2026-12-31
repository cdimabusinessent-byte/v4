"""Informational tenant goals API."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import TenantGoal
from app.services.tenancy import CurrentPrincipal, set_database_tenant


class GoalRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    target_value: float
    current_value: float = 0.0
    unit: str = Field(default="", max_length=24)


class GoalUpdateRequest(BaseModel):
    current_value: float | None = None
    status: str | None = Field(default=None, max_length=20)


def _serialize(row: TenantGoal) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "target_value": row.target_value,
        "current_value": row.current_value,
        "unit": row.unit,
        "status": row.status,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def build_goals_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(prefix="/api/goals", tags=["goals"])

    @router.get("")
    async def list_goals(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        rows = db.scalars(
            select(TenantGoal).where(TenantGoal.tenant_id == principal.scope.tenant_id).order_by(TenantGoal.id.asc())
        ).all()
        return {"goals": [_serialize(row) for row in rows], "notice": "Goals are informational and never override risk limits."}

    @router.post("")
    async def create_goal(
        payload: GoalRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        row = TenantGoal(
            tenant_id=principal.scope.tenant_id,
            title=payload.title.strip(),
            target_value=payload.target_value,
            current_value=payload.current_value,
            unit=payload.unit.strip(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"goal": _serialize(row)}

    @router.patch("/{goal_id}")
    async def update_goal(
        goal_id: int,
        payload: GoalUpdateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        row = db.scalar(
            select(TenantGoal).where(TenantGoal.id == goal_id, TenantGoal.tenant_id == principal.scope.tenant_id)
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Goal not found.")
        if payload.current_value is not None:
            row.current_value = payload.current_value
        if payload.status is not None:
            row.status = payload.status
        db.commit()
        db.refresh(row)
        return {"goal": _serialize(row)}

    @router.delete("/{goal_id}")
    async def delete_goal(
        goal_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        row = db.scalar(
            select(TenantGoal).where(TenantGoal.id == goal_id, TenantGoal.tenant_id == principal.scope.tenant_id)
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Goal not found.")
        db.delete(row)
        db.commit()
        return {"deleted": True}

    return router
