from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.ai_credentials import AiCredentialService
from app.services.entitlements import require_feature
from app.services.tenancy import TenantScope


class SaveAiCredentialsBody(BaseModel):
    api_key: str = Field(default="", max_length=500)
    model_id: str = Field(default="", max_length=120)
    api_url: str = Field(default="", max_length=500)
    enabled: bool = True


class RefreshNewsBiasBody(BaseModel):
    headlines: str = Field(default="", max_length=4000)


def _scope(request: Request) -> TenantScope:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Not authenticated.")
    return TenantScope(tenant_id=getattr(principal, "tenant_id", "local"))


def build_ai_credentials_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    settings: Any,
) -> APIRouter:
    router = APIRouter(tags=["ai-credentials"])
    service = AiCredentialService(settings)

    @router.get("/api/me/ai-credentials")
    async def get_credentials(
        request: Request,
        _: None = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request)
        require_feature(db, scope, "ai.news")
        row = service.get(db, scope)
        if row is None:
            return {"schema_version": "1.0", "configured": False, "encryption_ready": service.encryption_ready}
        return {"schema_version": "1.0", "configured": True, "encryption_ready": service.encryption_ready, **service._serialize(row)}

    @router.post("/api/me/ai-credentials")
    async def save_credentials(
        body: SaveAiCredentialsBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request)
        require_feature(db, scope, "ai.news")
        try:
            result = service.save(
                db,
                scope,
                api_key=body.api_key,
                model_id=body.model_id,
                api_url=body.api_url,
                enabled=body.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"schema_version": "1.0", **result}

    @router.post("/api/me/ai-credentials/test")
    async def test_credentials(
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request)
        require_feature(db, scope, "ai.news")
        from app.services.news_bias import NewsBiasService

        service = NewsBiasService.from_context(settings, db=db, scope=scope, headlines="Test connection.")
        if not service.client.is_configured():
            return {"schema_version": "1.0", "ok": False, "error": "AI client not configured."}
        try:
            text = await service.client.chat([{"role": "user", "content": "Reply with OK."}])
            return {"schema_version": "1.0", "ok": True, "response": text[:200]}
        except Exception as exc:  # noqa: BLE001
            return {"schema_version": "1.0", "ok": False, "error": "AI request failed. Check the URL, key, and model."}

    @router.post("/api/me/ai-credentials/refresh")
    async def refresh_news_bias(
        body: RefreshNewsBiasBody,
        request: Request,
        _: None = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = _scope(request)
        require_feature(db, scope, "ai.news")
        from app.services.news_bias import NewsBiasService

        service = NewsBiasService.from_context(settings, db=db, scope=scope, headlines=body.headlines or "No headlines provided.")
        result = await service.refresh()
        return {"schema_version": "1.0", **result}

    return router
