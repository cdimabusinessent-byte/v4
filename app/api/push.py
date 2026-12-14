"""Push subscription and notification endpoints. No private values are returned."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.services import push as push_service


def build_push_router(
    *,
    read_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["push"], prefix="/api/push")

    @router.get("/key")
    def get_key(request: Request, principal: Any = Depends(read_dependency)) -> dict[str, Any]:
        settings = request.app.state.settings
        ready = push_service.push_ready(settings)
        return {"enabled": ready, "public_key": push_service.public_key(settings) if ready else ""}

    @router.post("/subscriptions")
    async def create_subscription(
        request: Request,
        principal: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        try:
            return push_service.subscribe(db, principal, payload)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/subscriptions/revoke")
    async def revoke_subscription(
        request: Request,
        principal: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        endpoint = str(payload.get("endpoint") or "").strip() or None
        return {"revoked": push_service.revoke(db, principal, endpoint)}

    @router.get("/pending")
    def get_pending(principal: Any = Depends(read_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return {"items": push_service.pending(db, principal)}

    @router.post("/test")
    def send_test(
        request: Request,
        background: BackgroundTasks,
        principal: Any = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        item = push_service.queue(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            category="PUSH_TEST",
            severity="INFO",
            message="Test alert from Beacon. This device receives operational alerts.",
            url_path="/",
        )
        settings = request.app.state.settings
        # The request session closes before this task runs, so open a new one.
        background.add_task(
            push_service.dispatch_for_user,
            settings,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            session_factory=SessionLocal,
        )
        return {"queued": item.id}

    return router
