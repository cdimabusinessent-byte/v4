"""Beacon AI companion endpoints (docs/AI_COMPANION_PLAN.md, Phase B).

Every route reads the stored entitlement. The message route also checks the
monthly message quota and counts one use only after a stored answer. The AI
never trades and never sits on the order path.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.ai_companion import (
    AICompanionInputError,
    AICompanionUnavailable,
    AiCompanionService,
)
from app.services.entitlements import (
    consume_quota,
    require_feature,
    require_quota,
    require_write_allowed,
)
from app.services.tenancy import CurrentPrincipal

FEATURE = "ai.companion"
QUOTA_METRIC = "ai_messages_per_month"


class MessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None
    mode: str = Field(default="advice", max_length=20)
    personality: str = Field(default="mentor", max_length=20)
    knowledge_level: str = Field(default="beginner", max_length=20)


def build_companion_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    settings: Any,
) -> APIRouter:
    router = APIRouter(prefix="/api/companion", tags=["ai-companion"])
    service = AiCompanionService(settings)

    @router.get("/conversations")
    async def list_conversations(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        return {
            "schema_version": "1.0",
            "conversations": service.list_conversations(db, principal.scope),
        }

    @router.get("/conversations/{conversation_id}")
    async def conversation_messages(
        conversation_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        if service.get_conversation(db, principal.scope, conversation_id) is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {
            "schema_version": "1.0",
            "conversation_id": conversation_id,
            "messages": service.list_messages(db, principal.scope, conversation_id),
        }

    @router.post("/messages")
    async def send_message(
        payload: MessageRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        require_write_allowed(db, scope)
        require_feature(db, scope, FEATURE)
        require_quota(db, scope, QUOTA_METRIC)
        try:
            reply = await service.ask(
                db,
                scope,
                message=payload.message,
                conversation_id=payload.conversation_id,
                mode=payload.mode,
                personality=payload.personality,
                knowledge_level=payload.knowledge_level,
            )
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except AICompanionUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        consume_quota(db, scope, QUOTA_METRIC)
        db.commit()
        return {"schema_version": "1.0", **reply}

    @router.get("/usage")
    async def usage(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        return {"schema_version": "1.0", **service.usage_snapshot(db, principal.scope)}

    return router
