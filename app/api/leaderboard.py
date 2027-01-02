"""Opt-in paper leaderboard API (TODO item 16).

The public board route carries no tenant data beyond consented pseudonyms and
paper metrics. Every write route needs a signed-in principal with CSRF scope.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.leaderboard import (
    LeaderboardError,
    LeaderboardNotFound,
    LeaderboardService,
)
from app.services.tenancy import CurrentPrincipal


class OptInBody(BaseModel):
    strategy_config_id: int = Field(gt=0)
    pseudonym: str | None = Field(default=None, max_length=24)
    consent_version: str = Field(min_length=1, max_length=20)


def build_leaderboard_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    settings: Any,
) -> APIRouter:
    router = APIRouter(prefix="/api/leaderboard", tags=["leaderboard"])

    def service() -> LeaderboardService:
        return LeaderboardService(settings)

    @router.get("")
    async def public_leaderboard(
        period: str | None = Query(default=None, max_length=7),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            return service().public_board(db, period=period)
        except LeaderboardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/consent")
    async def consent_info(
        _: CurrentPrincipal = Depends(operator_dependency),
    ) -> dict[str, Any]:
        return {"schema_version": "1.0", **service().consent_info()}

    @router.get("/me")
    async def my_entries(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        return {
            "schema_version": "1.0",
            "consent": svc.consent_info(),
            "entries": svc.list_mine(db, principal.scope),
        }

    @router.post("/opt-in")
    async def opt_in(
        body: OptInBody,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            entry = service().opt_in(
                db,
                principal.scope,
                strategy_config_id=body.strategy_config_id,
                pseudonym=body.pseudonym,
                consent_version=body.consent_version,
            )
        except LeaderboardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "schema_version": "1.0",
            "entry": entry,
            "message": "Your paper scorecard is on the leaderboard. You can withdraw at any time.",
        }

    @router.post("/{entry_id}/refresh")
    async def refresh_entry(
        entry_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            entry = service().refresh_entry(db, principal.scope, entry_id)
        except LeaderboardNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except LeaderboardError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", "entry": entry, "message": "Paper scorecard snapshot updated."}

    @router.post("/{entry_id}/withdraw")
    async def withdraw_entry(
        entry_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            entry = service().withdraw(db, principal.scope, entry_id)
        except LeaderboardNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "schema_version": "1.0",
            "entry": entry,
            "message": "Withdrawn. The entry is off the public leaderboard.",
        }

    return router
