from __future__ import annotations

import hashlib
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import (
    _build_auth_rate_limit_key,
    _csrf_token,
    _web_csrf_response,
    _web_session_response,
    get_mobile_auth_service,
    require_csrf,
    require_current_principal,
)
from app.database import get_db
from app.models import TenantAuditEvent, TenantPrivacyRequest
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services import push as push_service
from app.services.mfa import MfaService
from app.services.credits import consume_credits, cost_for, require_credits
from app.services.entitlements import require_feature
from app.services.tenancy import TenantScope, record_tenant_audit


class _SwitchBody(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)


def _principal_scope(result: dict[str, Any]) -> TenantScope:
    user = result.get("user") or {}
    return TenantScope(tenant_id=str(user.get("tenant_id") or ""))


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
        limiter = request.app.state.auth_rate_limiter
        key = _build_auth_rate_limit_key(request, "register", payload.email)
        retry_after = limiter.retry_after_seconds(db, key)
        if retry_after is not None:
            raise HTTPException(status_code=429, detail=f"Too many sign-up attempts. Retry in {retry_after} seconds.")
        invite_code = request.headers.get("X-Invite-Code") or request.headers.get("X-Registration-Invite")
        try:
            if request.app.state.settings.saas_registration_invite_required:
                result = auth.register_user(
                    db,
                    payload,
                    invite_code=invite_code,
                    invite_required=True,
                )
            else:
                result = auth.register_user(db, payload)
        except ValueError as exc:
            limiter.record_failure(db, key)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        limiter.reset(db, key)
        record_tenant_audit(db, _principal_scope(result), action="USER_REGISTERED", resource_type="USER", resource_id=result["user"]["user_id"])
        return _web_session_response(request, result)

    @router.post("/api/auth/password-reset/request")
    async def request_password_reset(
        request: Request,
        payload: dict[str, Any],
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        # The token is delivered out of band (email). The response is the same
        # whether or not the email exists, so it leaks nothing.
        email = str(payload.get("email") or "").strip().lower()
        limiter: Any = request.app.state.auth_rate_limiter
        # Limit by client IP only. A key that includes the email would let
        # one client flood many mailboxes by changing the target address.
        key = _build_auth_rate_limit_key(request, "password-reset")
        retry_after = limiter.retry_after_seconds(db, key)
        if retry_after is not None:
            raise HTTPException(status_code=429, detail=f"Too many password reset requests. Retry in {retry_after} seconds.")
        limiter.record_failure(db, key)
        token = auth.create_password_reset_token(db, email)
        deliver = getattr(request.app.state, "password_reset_deliver", None)
        if token is not None and callable(deliver):
            deliver(email, token)
        return {"status": "ok"}

    @router.post("/api/auth/password-reset/confirm")
    async def confirm_password_reset(
        request: Request,
        payload: dict[str, Any],
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        limiter: Any = request.app.state.auth_rate_limiter
        key = _build_auth_rate_limit_key(request, "password-reset-confirm")
        retry_after = limiter.retry_after_seconds(db, key)
        if retry_after is not None:
            raise HTTPException(status_code=429, detail=f"Too many password reset attempts. Retry in {retry_after} seconds.")
        try:
            auth.reset_password(db, str(payload.get("token") or ""), str(payload.get("new_password") or ""))
        except ValueError as exc:
            limiter.record_failure(db, key)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        limiter.reset(db, key)
        return {"status": "password_changed"}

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
        # Picker probe: password passed, names may show, but no session
        # is opened yet. The real sign-in below creates exactly one.
        if getattr(payload, "workspaces_only", False):
            return JSONResponse({"workspaces": result.get("workspaces", [])})
        if result.get("mfa_required"):
            return JSONResponse({"mfa_required": True, "mfa_token": result["mfa_token"]})
        return _web_session_response(request, result)

    @router.post("/api/auth/logout")
    async def web_logout(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        # Revoke the session the caller authenticated with, whichever
        # transport carried it (cookie or bearer). This is the sign-out the
        # account menu calls; a bearer session must die too.
        auth.revoke_session_by_id(db, principal.session_id)
        raw_token = request.cookies.get(request.app.state.settings.saas_cookie_name, "")
        if raw_token:
            try:
                auth.revoke_session(db, raw_token)
            except ValueError:
                pass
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

    @router.get("/api/me/workspaces")
    async def current_workspaces(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        return {"items": auth.list_workspaces(db, principal.user_id), "current_tenant_id": principal.tenant_id}

    @router.get("/api/me/csrf")
    async def current_csrf(
        request: Request,
        principal: Any = Depends(require_current_principal),
    ) -> JSONResponse:
        return _web_csrf_response(request, principal)

    @router.post("/api/me/workspaces/switch")
    async def switch_workspace(
        payload: _SwitchBody, request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        try:
            result = auth.switch_workspace_session(db, principal, payload.tenant_id)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return _web_session_response(request, result)

    @router.get("/api/me/audit")
    async def current_user_audit(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
        action: str | None = None,
        resource_type: str | None = None,
        result: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        stmt = select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == principal.tenant_id)
        if action:
            stmt = stmt.where(TenantAuditEvent.action == action)
        if resource_type:
            stmt = stmt.where(TenantAuditEvent.resource_type == resource_type)
        if result:
            stmt = stmt.where(TenantAuditEvent.result == result)
        safe_limit = max(1, min(limit, 500))
        safe_offset = max(0, offset)
        rows = db.scalars(stmt.order_by(TenantAuditEvent.created_at.desc()).offset(safe_offset).limit(safe_limit)).all()
        items = [
            {
                "action": row.action,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "result": row.result,
                "request_id": row.request_id,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]
        return {"items": items, "limit": safe_limit, "offset": safe_offset}

    @router.get("/api/me/audit/export")
    async def current_user_audit_export(
        principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        """Export the tenant's audit history. Free-text detail is excluded."""
        require_feature(db, principal.scope, "data.export")
        export_credit = cost_for("journal_export")
        require_credits(db, principal.scope, export_credit.bucket, export_credit.cost)
        rows = db.scalars(
            select(TenantAuditEvent)
            .where(TenantAuditEvent.tenant_id == principal.tenant_id)
            .order_by(TenantAuditEvent.created_at.desc())
            .limit(1000)
        ).all()
        consume_credits(db, principal.scope, export_credit.bucket, export_credit.cost, "journal_export")
        return {
            "items": [
                {
                    "action": row.action,
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "result": row.result,
                    "request_id": row.request_id,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]
        }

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
        return {"items": [{"id": row.id, "request_type": row.request_type, "status": row.status, "artifact_reference": row.artifact_reference, "requested_at": row.requested_at.isoformat(), "completed_at": row.completed_at.isoformat() if row.completed_at else None} for row in rows]}

    @router.post("/api/me/privacy-requests/process")
    async def process_my_privacy_requests(
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        """Run this tenant's pending privacy requests now (export or delete)."""
        from app.services.privacy import PrivacyService

        service = PrivacyService()
        try:
            items = service.process_pending(db, principal.scope)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"items": items, "processed": len(items)}

    @router.post("/api/me/mfa/setup")
    async def mfa_setup(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        from app.models import AppUser

        user = db.get(AppUser, principal.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        service = MfaService(settings=request.app.state.settings)
        return service.setup(db, user)

    @router.post("/api/me/mfa/verify-setup")
    async def mfa_verify_setup(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        from app.models import AppUser

        user = db.get(AppUser, principal.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        service = MfaService(settings=request.app.state.settings)
        ok = service.verify_setup(db, user, str(payload.get("code") or ""))
        if not ok:
            raise HTTPException(status_code=400, detail="Invalid MFA code.")
        return {"status": "mfa_enabled"}

    @router.post("/api/me/mfa/disable")
    async def mfa_disable(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        from app.models import AppUser

        user = db.get(AppUser, principal.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        service = MfaService(settings=request.app.state.settings)
        ok = service.disable(db, user, str(payload.get("code") or ""))
        if not ok:
            raise HTTPException(status_code=400, detail="Invalid MFA code.")
        return {"status": "mfa_disabled"}

    @router.post("/api/auth/mfa/verify")
    async def mfa_verify(
        request: Request,
        db: Session = Depends(database_dependency),
        auth: Any = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        payload = await request.json()
        mfa_token = str(payload.get("mfa_token") or "")
        limiter: Any = request.app.state.auth_rate_limiter
        # One key follows the challenge (hashed token), so a single challenge
        # locks after repeated failures. The second key limits one client IP.
        token_key = "mfa-verify-token:" + hashlib.sha256(mfa_token.encode("utf-8")).hexdigest()[:24]
        ip_key = _build_auth_rate_limit_key(request, "mfa-verify")
        service = MfaService(settings=request.app.state.settings)
        for key in (token_key, ip_key):
            retry_after = limiter.retry_after_seconds(db, key)
            if retry_after is not None:
                if key == token_key:
                    # True lockout: the challenge is dead and cannot resume
                    # after the rate-limit window ends.
                    service.invalidate_challenge(db, mfa_token)
                raise HTTPException(status_code=429, detail=f"Too many MFA attempts. Retry in {retry_after} seconds.")
        user = service.verify_challenge(db, mfa_token, str(payload.get("code") or ""))
        if user is None:
            limiter.record_failure(db, token_key)
            limiter.record_failure(db, ip_key)
            if limiter.retry_after_seconds(db, token_key) is not None:
                service.invalidate_challenge(db, mfa_token)
            raise HTTPException(status_code=400, detail="Invalid or expired MFA challenge.")
        limiter.reset(db, token_key)
        # create session via auth service helper
        session = auth._create_session(db, user=user, device_name=payload.get("device_name"))
        return _web_session_response(request, {"user": auth._serialize_user(user), "session": session})

    @router.post("/api/me/mfa/recovery-codes")
    async def mfa_recovery_codes(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        from app.models import AppUser

        user = db.get(AppUser, principal.user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        service = MfaService(settings=request.app.state.settings)
        if not service.verify_code(db, user.id, str(payload.get("code") or "")):
            raise HTTPException(status_code=400, detail="Invalid MFA code.")
        codes = service.regenerate_recovery_codes(db, user)
        delivery = str(payload.get("delivery") or "download").lower()
        if delivery == "email":
            deliver = getattr(request.app.state, "mfa_recovery_deliver", None)
            if not callable(deliver):
                raise HTTPException(status_code=503, detail="Email delivery is not configured.")
            deliver(user.email, codes)
            return {"status": "sent"}
        return {"recovery_codes": codes}

    return router
