"""Strategy assistant chat endpoints (TODO item 20).

Chat history is tenant-scoped. The assistant uses the tenant's BYOK key when
enabled, enforces a daily message limit and a short rate limit, and writes an
audit event for each message. It never saves a strategy and never places an
order.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.strategy_assistant import (
    StrategyAssistantNotFound,
    StrategyAssistantRateLimited,
    StrategyAssistantService,
    StrategyAssistantUnavailable,
)
from app.services.tenancy import CurrentPrincipal


class ConversationCreateBody(BaseModel):
    title: str = Field(default="", max_length=120)


class MessageBody(BaseModel):
    text: str = Field(default="", max_length=4000)
    conversation_id: int | None = Field(default=None, gt=0)


def build_strategy_assistant_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    settings: Any,
) -> APIRouter:
    router = APIRouter(prefix="/api/strategy-assistant", tags=["strategy-assistant"])

    def service() -> StrategyAssistantService:
        return StrategyAssistantService(settings)

    @router.get("/conversations")
    async def list_conversations(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        return {
            "schema_version": "1.0",
            "conversations": svc.list_conversations(db, principal.scope),
            "usage": svc.usage_snapshot(db, principal.scope),
        }

    @router.post("/conversations")
    async def create_conversation(
        body: ConversationCreateBody,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        return {"schema_version": "1.0", "conversation": svc.create_conversation(db, principal.scope, title=body.title)}

    @router.get("/conversations/{conversation_id}")
    async def get_conversation(
        conversation_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        try:
            conversation = svc.get_conversation(db, principal.scope, conversation_id)
            messages = svc.list_messages(db, principal.scope, conversation_id)
        except StrategyAssistantNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "schema_version": "1.0",
            "conversation": svc._conversation_payload(conversation),
            "messages": messages,
            "usage": svc.usage_snapshot(db, principal.scope),
        }

    @router.delete("/conversations/{conversation_id}")
    async def delete_conversation(
        conversation_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        try:
            svc.archive_conversation(db, principal.scope, conversation_id)
        except StrategyAssistantNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"schema_version": "1.0", "deleted": True, "id": conversation_id}

    @router.post("/messages")
    async def send_message(
        body: MessageBody,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        try:
            result = await svc.send_message(db, principal.scope, body.conversation_id, body.text)
        except StrategyAssistantNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except StrategyAssistantRateLimited as exc:
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": str(exc.retry_after_seconds)},
            ) from exc
        except StrategyAssistantUnavailable as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.get("/usage")
    async def get_usage(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        svc = service()
        return {"schema_version": "1.0", **svc.usage_snapshot(db, principal.scope)}

    return router
