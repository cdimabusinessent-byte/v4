from __future__ import annotations

import hashlib
import hmac
from typing import Any, Callable

from fastapi import Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import get_db
from app.schemas import Mt5ProfileCreateRequest, OwnerScopedRequest
from app.models import AppUser
from app.services.api_keys import API_KEY_SCOPES, parse_scopes, touch_key, verify_key_for_bearer
from app.services.auth import MobileAuthService
from app.services.entitlements import require_feature
from app.services.tenancy import CurrentPrincipal, TenantScope, PlatformScope, require_active_membership, set_database_tenant


def get_trading_service(request: Request) -> Any:
    return request.app.state.trading_service


def get_mt5_profile_service(request: Request) -> Any:
    return request.app.state.mt5_profile_service

def get_paper_ledger_service(request: Request) -> Any:
    return request.app.state.paper_ledger_service


def get_mobile_auth_service(request: Request) -> MobileAuthService:
    return request.app.state.mobile_auth_service


def enforce_write_access(
    request: Request,
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> None:
    settings: Settings = request.app.state.settings
    client_host = request.client.host if request.client else ""

    # In production (legacy_control_api_enabled=false), require session auth
    if not settings.legacy_control_api_enabled:
        raise HTTPException(status_code=401, detail="Authentication required.")

    if client_host not in settings.effective_control_allowed_ips:
        raise HTTPException(status_code=403, detail="Write access denied for this client IP.")

    if settings.control_api_key_is_configured and x_control_key != settings.control_api_key:
        raise HTTPException(status_code=401, detail="Invalid control API key.")


def enforce_operator_access(
    request: Request,
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> None:
    enforce_write_access(request, x_control_key)


def require_platform_access(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> PlatformScope:
    """Require platform administrator access.
    
    In production (legacy_control_api_enabled=false), this requires a valid session
    with PLATFORM_ADMIN role. In development, it falls back to IP/control-key check
    when legacy_control_api_enabled=true.
    """
    settings: Settings = request.app.state.settings
    
    # First try to get session principal
    raw_token = (x_session_token or "").strip()
    if not raw_token and (authorization or "").lower().startswith("bearer "):
        raw_token = (authorization or "")[7:].strip()
    if not raw_token:
        raw_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    
    if raw_token:
        try:
            context = request.app.state.mobile_auth_service.get_session_context(db, raw_token)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="Invalid or expired session.") from exc
        
        principal = context.get("principal")
        if isinstance(principal, CurrentPrincipal):
            # Check if user has platform admin role
            if principal.role == "PLATFORM_ADMIN" and settings.saas_platform_admin_enabled:
                return PlatformScope(
                    actor_user_id=principal.user_id,
                    actor_public_id=principal.user_public_id,
                    session_id=principal.session_id,
                    request_id=request.headers.get("X-Request-Id"),
                    reason="platform_admin_access"
                )
            # Non-platform-admin users cannot access platform routes
            raise HTTPException(status_code=403, detail="Platform administrator access required.")
    
    # Fallback to legacy IP/control-key check only in development
    if settings.legacy_control_api_enabled:
        client_host = request.client.host if request.client else ""
        if client_host in settings.effective_control_allowed_ips:
            if not settings.control_api_key_is_configured or x_control_key == settings.control_api_key:
                # Create a platform scope for legacy access
                return PlatformScope(
                    actor_user_id=0,
                    actor_public_id="legacy",
                    session_id=0,
                    request_id=request.headers.get("X-Request-Id"),
                    reason="legacy_control_api"
                )
    
    raise HTTPException(status_code=401, detail="Platform administrator authentication required.")


def require_tenant_or_platform(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> TenantScope | PlatformScope:
    """Require either tenant session or platform access.
    
    In production: requires tenant session OR platform admin session
    In legacy mode: falls back to control key for platform access
    """
    settings: Settings = request.app.state.settings
    
    # First try tenant session
    raw_token = (x_session_token or "").strip()
    if not raw_token and (authorization or "").lower().startswith("bearer "):
        raw_token = (authorization or "")[7:].strip()
    if not raw_token:
        raw_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    
    if raw_token:
        try:
            context = request.app.state.mobile_auth_service.get_session_context(db, raw_token)
        except ValueError as exc:
            pass  # Fall through to platform access
        else:
            principal = context.get("principal")
            if isinstance(principal, CurrentPrincipal):
                return principal.scope
            # Convert to tenant scope
            user = context["user"]
            session = context["session"]
            return TenantScope(
                tenant_id=str(context.get("tenant_id") or context.get("owner_id")),
                actor_user_id=int(user.get("internal_id") or 0),
                actor_public_id=str(user.get("user_id") or user.get("owner_id")),
                session_id=int(session.get("session_id") or 0),
                role="OWNER",
                request_id=request.headers.get("X-Request-Id"),
            )
    
    # Fallback to platform access (with legacy support)
    return require_platform_access(request, db, authorization, x_session_token, x_control_key)


def require_platform_write(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> PlatformScope:
    """Require platform administrator write access with CSRF validation."""
    platform_scope = require_platform_access(request, db, authorization, x_session_token, x_control_key)
    
    # Validate CSRF for session-based access
    settings: Settings = request.app.state.settings
    cookie_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    if cookie_token:
        expected = _csrf_token(settings, cookie_token)
        if not x_csrf_token or not hmac.compare_digest(expected, x_csrf_token.strip()):
            raise HTTPException(status_code=403, detail="CSRF validation failed.")
    
    return platform_scope


def _build_auth_rate_limit_key(request: Request, action: str, identifier: str | None = None) -> str:
    client_host = request.client.host if request.client else "unknown"
    normalized_identifier = (identifier or "").strip().lower() or "anonymous"
    return f"{action}:{client_host}:{normalized_identifier}"


def _extract_session_token(
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    direct_token = (x_session_token or "").strip()
    if direct_token:
        return direct_token
    auth_header = (authorization or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    raise HTTPException(status_code=401, detail="Session token is required.")


def _csrf_token(settings: Settings, raw_session_token: str) -> str:
    key = settings.saas_csrf_signing_key.strip() or settings.mt5_profile_encryption_key.strip() or "development-only-beacon-csrf-key"
    return hmac.new(key.encode("utf-8"), raw_session_token.encode("utf-8"), hashlib.sha256).hexdigest()


def _principal_from_api_key(request: Request, db: Session, raw_key: str) -> CurrentPrincipal | None:
    """Build the caller from a personal API key, or None if the key is dead.

    The key row names the tenant and the user. The user must still be
    active and a member of that tenant, the same checks a session makes.
    Every key login also checks the current plan. A key created on Desk
    stops working after a downgrade to a plan without ``api.access``.
    The mark ``auth_via_api_key`` tells the browser-only routes to refuse.
    PlanRequired is raised unchanged, so it still becomes the app's 402.
    """
    row = verify_key_for_bearer(db, raw_key)
    if row is None:
        return None
    user = db.get(AppUser, row.user_id)
    if user is None or not user.is_active:
        return None
    try:
        membership = require_active_membership(db, tenant_id=row.tenant_id, user_id=user.id)
    except ValueError:
        return None
    set_database_tenant(db, row.tenant_id)
    principal = CurrentPrincipal(
        user_id=user.id,
        user_public_id=user.public_id,
        tenant_id=row.tenant_id,
        role=membership.role,
        session_id=0,
        email=user.email,
        display_name=user.display_name,
        request_id=request.headers.get("X-Request-Id"),
        auth_via_api_key=True,
        api_key_scopes=parse_scopes(row.scopes),
    )
    require_feature(db, principal.scope, "api.access")
    touch_key(db, row)
    db.commit()
    request.state.principal = principal
    request.state.api_key_id = row.id
    return principal


def _resolve_principal(
    request: Request,
    db: Session,
    authorization: str | None,
    x_session_token: str | None,
) -> CurrentPrincipal | None:
    """Resolve session, then API key. Session wins when both are present.

    A bearer value that starts with ``beacon_`` can only be a key, so it
    goes straight to the key check. Any other bearer value is a session
    token, as before. A bad key gives 401, never a silent pass.
    """
    settings: Settings = request.app.state.settings
    raw_token = (x_session_token or "").strip()
    bearer = ""
    if (authorization or "").lower().startswith("bearer "):
        bearer = (authorization or "")[7:].strip()
    if bearer.startswith("beacon_") and not raw_token:
        principal = _principal_from_api_key(request, db, bearer)
        if principal is None:
            raise HTTPException(status_code=401, detail="Invalid or revoked API key.")
        return principal
    if not raw_token:
        raw_token = bearer or request.cookies.get(settings.saas_cookie_name, "").strip()
    if not raw_token:
        return None
    try:
        context = request.app.state.mobile_auth_service.get_session_context(db, raw_token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired session.") from exc
    principal = context.get("principal")
    if not isinstance(principal, CurrentPrincipal):
        user = context["user"]
        session = context["session"]
        principal = CurrentPrincipal(
            user_id=int(user.get("internal_id") or 0),
            user_public_id=str(user.get("user_id") or user.get("owner_id")),
            tenant_id=str(context.get("tenant_id") or context.get("owner_id")),
            role="OWNER",
            session_id=int(session.get("session_id") or 0),
            email=str(user.get("email") or ""),
            display_name=str(user.get("display_name") or ""),
        )
    resolved = CurrentPrincipal(
        user_id=principal.user_id,
        user_public_id=principal.user_public_id,
        tenant_id=principal.tenant_id,
        role=principal.role,
        session_id=principal.session_id,
        email=principal.email,
        display_name=principal.display_name,
        request_id=request.headers.get("X-Request-Id"),
    )
    request.state.principal = resolved
    return resolved


def require_current_principal(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> CurrentPrincipal:
    principal = _resolve_principal(request, db, authorization, x_session_token)
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return principal


def optional_current_principal(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> CurrentPrincipal | None:
    """Resolve a session principal without requiring one.

    Invalid or expired tokens are treated as anonymous so callers can decide
    between a redirect, a deprecation response, or a legacy development path.
    """
    settings: Settings = request.app.state.settings
    try:
        principal = _resolve_principal(request, db, authorization, x_session_token)
    except HTTPException:
        return None
    if principal is not None:
        return principal
    return None


def require_legacy_dashboard_access(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> CurrentPrincipal | None:
    """Dashboard gate that lets the handler choose between 307 and 410 in production.

    In development, an authenticated principal or the legacy IP/control-key path
    is accepted. In production, the handler receives the principal when one is
    valid and ``None`` otherwise; it must never render tenant data without a
    principal.
    """
    settings: Settings = request.app.state.settings
    principal = optional_current_principal(request, db, authorization, x_session_token)
    if not settings.legacy_control_api_enabled:
        return principal
    if principal is not None:
        return principal

    client_host = request.client.host if request.client else ""
    if client_host not in settings.effective_control_allowed_ips:
        raise HTTPException(status_code=403, detail="Dashboard access denied for this client IP.")
    if settings.control_api_key_is_configured and x_control_key != settings.control_api_key:
        raise HTTPException(status_code=401, detail="Invalid control API key.")
    return None


WRITE_ROLES = {"OWNER", "ADMIN", "TRADER"}


def _check_csrf(request: Request, x_csrf_token: str | None) -> None:
    """Refuse a cookie session that does not send the right CSRF token."""
    settings: Settings = request.app.state.settings
    cookie_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    if not cookie_token:
        # No cookie means a bearer/header session. The caller had to read
        # the token out of band, so a cross-site form cannot replay it.
        # Cookie sessions must send the token. Tests that sign in by
        # cookie must send it too (CSRF is not skipped in production).
        return
    expected = _csrf_token(settings, cookie_token)
    if not x_csrf_token or not hmac.compare_digest(expected, x_csrf_token.strip()):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")


def _check_write_role(principal: CurrentPrincipal) -> None:
    role = str(principal.role or "").upper()
    if role not in WRITE_ROLES and role != "PLATFORM_ADMIN":
        raise HTTPException(status_code=403, detail="Your role is read-only and cannot change this setting.")


def require_csrf(
    request: Request,
    principal: CurrentPrincipal = Depends(require_current_principal),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> CurrentPrincipal:
    if principal.auth_via_api_key:
        # One rule for every API-key write that has not opted in to a
        # named scope: keys have read-only access. Key management and
        # every other write need a session.
        raise HTTPException(status_code=403, detail="API keys have read-only access. Sign in to change this.")
    _check_csrf(request, x_csrf_token)
    return principal


def require_write_role(principal: CurrentPrincipal = Depends(require_csrf)) -> CurrentPrincipal:
    """Allow only roles that may change tenant operations.

    VIEWER is read-only. API keys never reach this check on a write,
    because require_csrf refuses them first.
    """
    _check_write_role(principal)
    return principal


def require_scoped_write(scope: str, *, role_required: bool = True) -> Callable[..., CurrentPrincipal]:
    """Build the dependency for one write route that accepts a scoped API key.

    A session caller keeps the CSRF check and the role check. An API-key
    caller skips CSRF (a bearer key is not a cookie) and must hold the
    named scope. The role check still applies unless ``role_required`` is
    false. Routes that keep ``require_csrf`` stay read-only for keys.
    """
    normalized = (scope or "").strip()
    if normalized not in API_KEY_SCOPES:
        raise ValueError(f"Unknown API key scope: {scope!r}")

    def dependency(
        request: Request,
        principal: CurrentPrincipal = Depends(require_current_principal),
        x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
    ) -> CurrentPrincipal:
        if principal.auth_via_api_key:
            scopes = principal.api_key_scopes
            if normalized not in scopes:
                raise HTTPException(status_code=403, detail=f"API key does not have the '{normalized}' scope.")
            if role_required:
                _check_write_role(principal)
            return principal
        _check_csrf(request, x_csrf_token)
        if role_required:
            _check_write_role(principal)
        return principal

    dependency.__name__ = "require_scoped_write"
    return dependency


def _reject_caller_ownership(payload: OwnerScopedRequest | Mt5ProfileCreateRequest) -> None:
    return None


def _build_mobile_profile_contract(
    request: Request,
    db: Session,
    mt5_profile_service: Any,
    owner_id: str,
) -> dict[str, Any]:
    items = mt5_profile_service.list_profiles(db, TenantScope(tenant_id=owner_id))
    active_profile = next((item for item in items if item.get("is_active")), None)
    settings: Settings = request.app.state.settings
    runtime_symbol = settings.mt5_symbol
    runtime_symbols = settings.effective_mt5_symbols
    runtime_volume_lots = settings.mt5_volume_lots
    runtime_has_credentials = settings.has_mt5_credentials

    if active_profile:
        runtime_symbols = active_profile.get("symbols") or settings.effective_mt5_symbols
        runtime_symbol = active_profile.get("primary_symbol") or (runtime_symbols[0] if runtime_symbols else settings.mt5_symbol)
        runtime_volume_lots = float(active_profile.get("volume_lots") or settings.mt5_volume_lots)
        runtime_has_credentials = bool(active_profile.get("password_configured") and active_profile.get("login") and active_profile.get("server"))

    return {
        "owner_id": owner_id,
        "runtime_source": "active_profile" if active_profile else "env",
        "encryption_ready": mt5_profile_service.encryption_ready,
        "active_profile": active_profile,
        "profiles": items,
        "mt5_runtime": {
            "symbol": runtime_symbol,
            "symbols": runtime_symbols,
            "volume_lots": runtime_volume_lots,
            "has_credentials": runtime_has_credentials,
        },
    }


def require_mobile_session(
    token: str = Depends(_extract_session_token),
    db: Session = Depends(get_db),
    mobile_auth_service: MobileAuthService = Depends(get_mobile_auth_service),
) -> dict[str, Any]:
    try:
        return mobile_auth_service.get_session_context(db, token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def _mobile_scope(session_context: dict[str, Any]) -> TenantScope:
    principal = session_context.get("principal")
    if isinstance(principal, CurrentPrincipal):
        return principal.scope
    return TenantScope(tenant_id=str(session_context["owner_id"]))


def _web_session_response(request: Request, result: dict[str, Any]) -> JSONResponse:
    settings: Settings = request.app.state.settings
    raw_token = str(result["session"]["token"])
    payload: dict[str, Any] = {
        "user": result["user"],
        "csrf_token": _csrf_token(settings, raw_token),
        "expires_at": result["session"]["expires_at"],
    }
    # Only real sign-ins carry the picker list. Register and switch
    # responses omit the field instead of pretending to be empty.
    if result.get("workspaces") is not None:
        payload["workspaces"] = result["workspaces"]
    response = JSONResponse(payload)
    response.set_cookie(
        settings.saas_cookie_name,
        raw_token,
        httponly=True,
        secure=settings.saas_cookie_secure,
        samesite="lax",
        path="/",
        max_age=max(1, int(settings.mobile_session_days)) * 86400,
    )
    return response


def _web_csrf_response(request: Request, principal: CurrentPrincipal) -> JSONResponse:
    """Re-mint the CSRF token for the cookie session on this request."""
    settings: Settings = request.app.state.settings
    raw_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    return JSONResponse({"csrf_token": _csrf_token(settings, raw_token) if raw_token else ""})


# Alias for readability
require_tenant_session = require_current_principal
