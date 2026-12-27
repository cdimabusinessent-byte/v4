"""Beacon AI companion endpoints (docs/AI_COMPANION_PLAN.md, Phase B).

Every route reads the stored entitlement. The message route delegates the
quota reservation to the service, which reserves before the AI call and
gives it back on failure. The AI never trades and never sits on the order path.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dependencies import get_trading_service, require_platform_access
from app.services.ai_companion import (
    AICompanionConflict,
    AICompanionInputError,
    AICompanionNotFound,
    AICompanionUnavailable,
    AiCompanionService,
    KNOWLEDGE_LEVELS,
    MODES,
    PERSONALITIES,
)
from app.services.ai_proactive import list_stored_events
from app.services.entitlements import require_feature, require_write_allowed
from app.services.tenancy import CurrentPrincipal, PlatformScope

FEATURE = "ai.companion"


class MessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None
    mode: str = Field(default="advice", max_length=20)
    personality: str = Field(default="mentor", max_length=20)
    knowledge_level: str | None = Field(default=None, max_length=20)


class PreferencesRequest(BaseModel):
    personality: str | None = Field(default=None, max_length=20)
    knowledge_level: str | None = Field(default=None, max_length=20)
    proactive_enabled: bool | None = None


class QuizAnswerRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=80)
    question_id: str = Field(min_length=1, max_length=80)
    chosen: str = Field(min_length=1, max_length=80)
    level: str | None = Field(default=None, max_length=20)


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

    @router.post("/messages/stream")
    async def send_message_stream(
        payload: MessageRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
        trading_service: Any = Depends(get_trading_service),
    ) -> StreamingResponse:
        scope = principal.scope
        require_write_allowed(db, scope)
        require_feature(db, scope, FEATURE)
        try:
            prep = await service.prepare_ask(
                db,
                scope,
                message=payload.message,
                conversation_id=payload.conversation_id,
                mode=payload.mode,
                personality=payload.personality,
                knowledge_level=payload.knowledge_level,
                idempotency_key=x_idempotency_key,
            )
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except AICompanionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except AICompanionUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        async def _events():
            async for event in service.stream_prepared(
                db, scope, prep, trading_service=trading_service
            ):
                name = str(event.get("event") or "message")
                data = json.dumps(event, default=str)
                yield f"event: {name}\ndata: {data}\n\n"

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/preferences")
    async def preferences(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        saved = service.get_preferences(db, principal.scope)
        return {
            "schema_version": "1.0",
            **saved,
            "modes": list(MODES),
            "personalities": list(PERSONALITIES),
            "knowledge_levels": list(KNOWLEDGE_LEVELS),
        }

    @router.put("/preferences")
    async def save_preferences(
        payload: PreferencesRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        require_write_allowed(db, scope)
        try:
            saved = service.update_preferences(
                db,
                scope,
                personality=payload.personality,
                knowledge_level=payload.knowledge_level,
                proactive_enabled=payload.proactive_enabled,
            )
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "schema_version": "1.0",
            **saved,
            "modes": list(MODES),
            "personalities": list(PERSONALITIES),
            "knowledge_levels": list(KNOWLEDGE_LEVELS),
        }

    @router.get("/lessons")
    async def lessons(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        level: str | None = Query(default=None, max_length=20),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        try:
            data = service.list_lessons(db, principal.scope, level=level)
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **data}

    @router.get("/lessons/{topic}")
    async def lesson(
        topic: str,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        level: str | None = Query(default=None, max_length=20),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        try:
            data = service.get_lesson(db, principal.scope, topic, level=level)
        except AICompanionNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **data}

    @router.get("/quiz")
    async def quiz(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        topic: str = Query(min_length=1, max_length=80),
        level: str | None = Query(default=None, max_length=20),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        try:
            data = service.get_quiz(db, principal.scope, topic, level=level)
        except AICompanionNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **data}

    @router.post("/quiz/answer")
    async def answer_quiz(
        payload: QuizAnswerRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        require_write_allowed(db, scope)
        require_feature(db, scope, FEATURE)
        try:
            data = service.record_quiz_answer(
                db,
                scope,
                topic=payload.topic,
                question_id=payload.question_id,
                chosen=payload.chosen,
                level=payload.level,
            )
        except AICompanionInputError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **data}

    @router.get("/progress")
    async def progress(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        topic: str | None = Query(default=None, max_length=80),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        return {
            "schema_version": "1.0",
            "progress": service.list_progress(db, principal.scope, topic=topic),
        }

    @router.get("/events")
    async def events(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        after_id: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> dict[str, Any]:
        require_feature(db, principal.scope, FEATURE)
        return {
            "schema_version": "1.0",
            **list_stored_events(db, principal.scope, after_id=after_id, limit=limit),
        }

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
