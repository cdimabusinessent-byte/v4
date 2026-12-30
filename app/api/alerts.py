from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services import alert_rules as alert_service


class CreateAlertRuleBody(BaseModel):
    name: str = Field(default="Alert", max_length=120)
    alert_type: str
    symbol: str | None = None
    condition: dict[str, Any] = Field(default_factory=dict)
    channels: list[str] = Field(default_factory=lambda: ["in_app"])
    enabled: bool = True
    cooldown_minutes: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None


class UpdateAlertRuleBody(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    condition: dict[str, Any] | None = None
    channels: list[str] | None = None
    cooldown_minutes: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None
    clear_expiry: bool = False


def build_alerts_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["alerts"])

    @router.get("/api/me/alert-rules")
    async def list_rules(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "rules": alert_service.list_rules(db, request.state.principal.scope),
        }

    @router.post("/api/me/alert-rules")
    async def create_rule(
        body: CreateAlertRuleBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            rule = alert_service.create_rule(
                db,
                request.state.principal.scope,
                name=body.name,
                alert_type=body.alert_type,
                symbol=body.symbol,
                condition=body.condition,
                channels=body.channels,
                enabled=body.enabled,
                cooldown_minutes=body.cooldown_minutes,
                expires_at=body.expires_at,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", "rule": rule, "message": "Alert rule created."}

    @router.patch("/api/me/alert-rules/{rule_id}")
    async def update_rule(
        rule_id: int,
        body: UpdateAlertRuleBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        rule = alert_service.update_rule(
            db,
            request.state.principal.scope,
            rule_id,
            name=body.name,
            enabled=body.enabled,
            condition=body.condition,
            channels=body.channels,
            cooldown_minutes=body.cooldown_minutes,
            expires_at=body.expires_at,
            clear_expiry=body.clear_expiry,
        )
        if rule is None:
            raise HTTPException(status_code=404, detail="Alert rule not found.")
        return {"schema_version": "1.0", "rule": rule, "message": "Alert rule updated."}

    @router.delete("/api/me/alert-rules/{rule_id}")
    async def delete_rule(
        rule_id: int,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        ok = alert_service.delete_rule(db, request.state.principal.scope, rule_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Alert rule not found.")
        return {"schema_version": "1.0", "deleted": True, "message": "Alert rule deleted."}

    return router
