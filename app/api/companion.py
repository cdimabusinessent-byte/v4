"""Beacon AI companion endpoints (docs/AI_COMPANION_PLAN.md, Phase B).

Every route reads the stored entitlement. The message route delegates the
quota reservation to the service, which reserves before the AI call and
gives it back on failure. The AI never trades and never sits on the order path.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dependencies import get_trading_service, require_platform_access
from app.services.ai_companion import (
    AICompanionConflict,
    AICompanionInputError,
    AICompanionUnavailable,
    AiCompanionService,
)
from app.services.entitlements import require_feature, require_write_allowed
from app.services.tenancy import CurrentPrincipal, PlatformScope

FEATURE = "ai.companion"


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

    @router.get("/context")
    async def context(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        symbol: str | None = Query(default=None, max_length=32),
        trading_service: Any = Depends(get_trading_service),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        package = await service.build_context(
            db,
            principal.scope,
            symbol=symbol,
            trading_service=trading_service,
        )
        return {
            "schema_version": "1.0",
            **package,
            "as_of": package.get("generated_at"),
            "stale": service.context_stale(package),
        }

    @router.post("/messages")
    async def send_message(
        payload: MessageRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
        trading_service: Any = Depends(get_trading_service),
    ) -> dict[str, Any]:
        scope = principal.scope
        require_write_allowed(db, scope)
        require_feature(db, scope, FEATURE)
        try:
            reply = await service.ask(
                db,
                scope,
                message=payload.message,
                conversation_id=payload.conversation_id,
                mode=payload.mode,
                personality=payload.personality,
                knowledge_level=payload.knowledge_level,
                idempotency_key=x_idempotency_key,
                trading_service=trading_service,
            )
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except AICompanionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except AICompanionUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"schema_version": "1.0", **reply}

    @router.get("/usage")
    async def usage(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        return {"schema_version": "1.0", **service.usage_snapshot(db, principal.scope)}

    @router.get("/admin/usage")
    async def admin_usage(
        platform_scope: PlatformScope = Depends(require_platform_access),
        db: Session = Depends(database_dependency),
        month: str | None = Query(default=None, max_length=7),
    ) -> dict[str, Any]:
        try:
            report = service.admin_usage_report(db, month=month)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **report}

    return router
