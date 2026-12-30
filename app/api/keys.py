from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.services import api_keys as key_service
from app.services import notifications as note_service
from app.services.api_keys import ApiKeyError, normalize_scopes
from app.services.entitlements import PlanRequired


class CreateKeyBody(BaseModel):
    label: str = Field(default="My key", max_length=120)
    scopes: list[str] = Field(default_factory=list)

    @field_validator("scopes")
    @classmethod
    def _check_scopes(cls, value: list[str]) -> list[str]:
        try:
            return normalize_scopes(value)
        except ApiKeyError as exc:
            raise ValueError(str(exc)) from exc


class MarkReadBody(BaseModel):
    notification_id: int


class SnoozeBody(BaseModel):
    notification_id: int
    minutes: int = Field(default=60, ge=1, le=1440)


class NotificationPreferencesBody(BaseModel):
    muted_categories: list[str] | None = None
    quiet_hours_start: int | None = Field(default=None, ge=0, le=23)
    quiet_hours_end: int | None = Field(default=None, ge=0, le=23)
    digest_frequency: str | None = None


def _require_key_manager(request: Request) -> None:
    """Only the owner or an admin may create a personal API key."""
    principal = getattr(request.state, "principal", None)
    role = str(getattr(principal, "role", "") or "").upper()
    if role not in {"OWNER", "ADMIN"}:
        raise HTTPException(status_code=403, detail="Only the owner or an admin can create API keys.")


def build_keys_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    """Personal API keys and in-app notices for one tenant.

    Reads and writes need a session. Writes also need the CSRF check.
    Key create and revoke need the ``api.access`` plan feature; the
    refusal already carries the unlock plan names (HTTP 402).
    """

    router = APIRouter(tags=["keys"])

    @router.get("/api/me/api-keys")
    async def list_keys(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"schema_version": "1.0", **key_service.list_keys(db, request.state.principal)}

    @router.post("/api/me/api-keys")
    async def create_key(
        body: CreateKeyBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        _require_key_manager(request)
        try:
            return {
                "schema_version": "1.0",
                **key_service.create_key(db, request.state.principal, body.label, body.scopes),
            }
        except PlanRequired:
            raise
        except ApiKeyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.post("/api/me/api-keys/{key_id}/revoke")
    async def revoke_key(
        key_id: int,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        try:
            return {"schema_version": "1.0", **key_service.revoke_key(db, request.state.principal, key_id)}
        except PlanRequired:
            raise
        except ApiKeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/me/notifications")
    async def list_notices(
        request: Request,
        category: str | None = None,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            **note_service.list_notifications(
                db, request.state.principal.scope, category=category
            ),
        }

    @router.post("/api/me/notifications/snooze")
    async def snooze_notice(
        body: SnoozeBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        row = note_service.snooze(
            db, request.state.principal.scope, body.notification_id, body.minutes
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Notice not found.")
        return {"schema_version": "1.0", "notification": row, "message": "Notice snoozed."}

    @router.get("/api/me/notification-preferences")
    async def read_notification_preferences(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            **note_service.get_preferences(db, request.state.principal.scope),
        }

    @router.post("/api/me/notification-preferences")
    async def write_notification_preferences(
        body: NotificationPreferencesBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        updates = body.model_dump(exclude_unset=True)
        prefs = note_service.set_preferences(db, request.state.principal.scope, updates)
        return {"schema_version": "1.0", **prefs, "message": "Alert preferences saved."}

    @router.post("/api/me/notifications/read")
    async def mark_read(
        body: MarkReadBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        row = note_service.mark_read(db, request.state.principal.scope, body.notification_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Notice not found.")
        return {"schema_version": "1.0", "notification": row, "message": "Notice marked read."}

    @router.post("/api/me/notifications/read-all")
    async def mark_all_read(
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        count = note_service.mark_all_read(db, request.state.principal.scope)
        return {"schema_version": "1.0", "marked_read": count, "message": "All notices marked read."}

    return router
