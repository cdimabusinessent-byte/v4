from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import (
    _build_auth_rate_limit_key,
    _csrf_token,
    _web_session_response,
    get_mobile_auth_service,
    require_csrf,
    require_current_principal,
)
from app.database import get_db
from app.models import TenantAuditEvent, TenantPrivacyRequest
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services import push as push_service
from app.services.tenancy import record_tenant_audit


def build_auth_router(
    *,
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["auth"])

    @router.post("/api/auth/register")
    async def web_register(
        request: Request,
        payload: MobileAuthRegisterRequest,
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        if not request.app.state.settings.saas_registration_enabled:
            raise HTTPException(status_code=403, detail="Public registration is disabled.")
        try:
            result = auth.register_user(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _web_session_response(request, result)

    @router.post("/api/auth/login")
    async def web_login(
        request: Request,
        payload: MobileAuthLoginRequest,
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        limiter: Any = request.app.state.auth_rate_limiter
        key = _build_auth_rate_limit_key(request, "web-login", payload.email)
        retry_after = limiter.retry_after_seconds(db, key)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail=f"Too many login attempts. Retry in {retry_after} seconds.",
            )
        try:
            result = auth.login_user(db, payload)
        except ValueError as exc:
            limiter.record_failure(db, key)
            raise HTTPException(status_code=401, detail="Invalid email or password.") from exc
        limiter.reset(db, key)
        return _web_session_response(request, result)

    @router.post("/api/auth/logout")
    async def web_logout(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        raw_token = request.cookies.get(request.app.state.settings.saas_cookie_name, "")
        if raw_token:
            auth.revoke_session(db, raw_token)
        push_service.revoke_for_session(db, getattr(principal, "session_id", None))
        response = JSONResponse({"status": "logged_out"})
        response.delete_cookie(request.app.state.settings.saas_cookie_name, path="/")
        return response

    @router.get("/api/me")
    async def current_user(principal: Any = Depends(require_current_principal)) -> dict[str, Any]:
        return {
            "user_id": principal.user_public_id,
            "email": principal.email,
            "display_name": principal.display_name,
            "role": principal.role,
        }

    @router.get("/api/me/sessions")
    async def current_user_sessions(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        return {"items": auth.list_sessions(db, principal)}

    @router.post("/api/me/sessions/revoke-others")
    async def revoke_other_sessions(
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        return {"revoked": auth.revoke_all_sessions(db, principal, except_session_id=principal.session_id)}

    @router.get("/api/me/audit")
    async def current_user_audit(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        rows = db.scalars(select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == principal.tenant_id).order_by(TenantAuditEvent.created_at.desc()).limit(200)).all()
        return {"items": [{"action": row.action, "resource_type": row.resource_type, "resource_id": row.resource_id, "result": row.result, "request_id": row.request_id, "created_at": row.created_at.isoformat()} for row in rows]}

    @router.post("/api/me/privacy-requests")
    async def create_privacy_request(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        request_type = str(payload.get("request_type", "")).strip().upper()
        if request_type not in {"EXPORT", "DELETE"}:
            raise HTTPException(status_code=422, detail="request_type must be EXPORT or DELETE.")
        item = TenantPrivacyRequest(tenant_id=principal.tenant_id, requested_by_user_id=principal.user_id, request_type=request_type, status="PENDING")
        db.add(item)
        db.commit()
        db.refresh(item)
        record_tenant_audit(db, principal.scope, action=f"PRIVACY_{request_type}_REQUESTED", resource_type="PRIVACY_REQUEST", resource_id=item.id)
        return {"id": item.id, "request_type": item.request_type, "status": item.status, "requested_at": item.requested_at.isoformat()}

    @router.get("/api/me/privacy-requests")
    async def list_privacy_requests(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        rows = db.scalars(select(TenantPrivacyRequest).where(TenantPrivacyRequest.tenant_id == principal.tenant_id, TenantPrivacyRequest.requested_by_user_id == principal.user_id).order_by(TenantPrivacyRequest.requested_at.desc())).all()
        return {"items": [{"id": row.id, "request_type": row.request_type, "status": row.status, "requested_at": row.requested_at.isoformat(), "completed_at": row.completed_at.isoformat() if row.completed_at else None} for row in rows]}

    return router
