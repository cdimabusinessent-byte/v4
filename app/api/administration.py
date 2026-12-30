from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from app.api.dependencies import (
    _build_mobile_profile_contract,
    _mobile_scope,
    _reject_caller_ownership,
    get_mobile_auth_service,
    get_mt5_profile_service,
    get_trading_service,
    require_csrf,
    require_current_principal,
    require_write_role,
    require_mobile_session,
)
from app.database import get_db
from app.services.credits import bucket_row, consume_credits, cost_for, require_credits
from app.services.entitlements import require_feature, require_write_allowed
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest, Mt5ProfileActivateRequest, Mt5ProfileCreateRequest, Mt5ProfileUpdateRequest, OwnerScopedRequest
from app.services.trading import TradingService


def _reject_mobile_viewer(session_context: Any) -> None:
    principal = session_context.get("principal")
    role = str(getattr(principal, "role", "") or "").upper()
    if not role:
        role = str((session_context.get("user") or {}).get("role") or "").upper()
    if role == "VIEWER":
        raise HTTPException(status_code=403, detail="Your role is read-only and cannot change this setting.")


def build_administration_router(
    *,
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
    profile_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["administration"])

    # --- MT5 Profile routes (web) ---

    @router.get("/api/mt5/profiles")
    async def list_mt5_profiles(
        principal: Any = Depends(require_current_principal),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        items = mt5_profile_service.list_profiles(db, principal.scope)
        return {
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": next((item for item in items if item.get("is_active")), None),
            "items": items,
        }

    @router.post("/api/mt5/profiles")
    async def create_mt5_profile(
        request: Request,
        payload: Mt5ProfileCreateRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        # A second profile is the `profiles.multi` feature; the first stays free.
        if mt5_profile_service.list_profiles(db, principal.scope):
            require_write_allowed(db, principal.scope)
            require_feature(db, principal.scope, "profiles.multi")
        try:
            _reject_caller_ownership(payload)
            create_payload = payload.model_copy(update={"set_active": False})
            profile = mt5_profile_service.create_profile(db, create_payload, principal.scope)
            active_profile = None
            if payload.set_active:
                active_profile = await mt5_profile_service.activate_runtime_profile(
                    db,
                    profile["id"],
                    scope=principal.scope,
                )
                profile = active_profile
                request.app.state.tenant_runtime.select_profile(db, principal.scope, profile["id"])
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "item": profile,
            "items": mt5_profile_service.list_profiles(db, principal.scope),
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": active_profile,
            "worker_status": "PENDING" if active_profile else None,
        }

    @router.patch("/api/mt5/profiles/{profile_id}")
    async def update_mt5_profile(
        profile_id: int,
        payload: Mt5ProfileUpdateRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            item = mt5_profile_service.update_profile(db, profile_id, principal.scope, payload)
        except ValueError as exc:
            message = str(exc)
            raise HTTPException(
                status_code=404 if "not found" in message.lower() else 400,
                detail="MT5 profile not found." if "not found" in message.lower() else message,
            ) from exc
        items = mt5_profile_service.list_profiles(db, principal.scope)
        return {
            "item": item,
            "items": items,
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": next((row for row in items if row.get("is_active")), None),
        }

    @router.post("/api/mt5/profiles/test")
    async def test_mt5_profile(
        payload: Mt5ProfileCreateRequest,
        principal: Any = Depends(require_write_role),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        _reject_caller_ownership(payload)
        return await mt5_profile_service.test_connection(payload)

    @router.post("/api/mt5/profiles/preview")
    async def preview_mt5_profile_snapshot(
        payload: Mt5ProfileCreateRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            preview_settings = mt5_profile_service.build_preview_settings_from_payload(payload)
            snapshot = await trading_service.build_snapshot_with_runtime_settings(
                db,
                preview_settings,
                market_data_symbol=preview_settings.mt5_symbol,
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Could not build the MT5 profile preview. Check the server and connection.") from exc
        return {
            "preview_profile": {
                "label": payload.label,
                "server": payload.server,
                "primary_symbol": preview_settings.mt5_symbol,
                "symbols": preview_settings.effective_mt5_symbols,
            },
            "snapshot": {
                "symbol": snapshot.symbol,
                "signal_symbol": snapshot.signal_symbol,
                "execution_symbol": snapshot.execution_symbol,
                "market_data_symbol": snapshot.market_data_symbol,
                "strategies": snapshot.strategy_names,
            },
        }

    @router.post("/api/mt5/profiles/{profile_id}/test")
    async def test_saved_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            return await mt5_profile_service.test_saved_profile(db, profile_id, principal.scope)
        except ValueError as exc:
            raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail="MT5 profile not found." if "not found" in str(exc).lower() else str(exc)) from exc

    @router.post("/api/mt5/profiles/{profile_id}/preview")
    async def preview_saved_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            preview_settings, profile = mt5_profile_service.build_preview_settings_from_profile(db, profile_id, principal.scope)
            snapshot = await trading_service.build_snapshot_with_runtime_settings(
                db,
                preview_settings,
                market_data_symbol=preview_settings.mt5_symbol,
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Could not build the MT5 profile preview. Check the server and connection.") from exc
        return {
            "profile": profile,
            "snapshot": {
                "symbol": snapshot.symbol,
                "signal_symbol": snapshot.signal_symbol,
                "execution_symbol": snapshot.execution_symbol,
                "market_data_symbol": snapshot.market_data_symbol,
                "strategies": snapshot.strategy_names,
            },
        }

    @router.post("/api/mt5/profiles/{profile_id}/activate")
    async def activate_mt5_profile(
        request: Request,
        profile_id: int,
        payload: Mt5ProfileActivateRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            profile = await mt5_profile_service.activate_runtime_profile(db, profile_id, scope=principal.scope)
            request.app.state.tenant_runtime.select_profile(db, principal.scope, profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail="MT5 profile not found." if "not found" in str(exc).lower() else str(exc)) from exc
        return {
            "item": profile,
            "items": mt5_profile_service.list_profiles(db, principal.scope),
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": profile,
            "worker_status": "PENDING",
        }

    @router.delete("/api/mt5/profiles/{profile_id}")
    async def delete_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            mt5_profile_service.delete_profile(db, profile_id, principal.scope)
        except ValueError as exc:
            raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail="MT5 profile not found." if "not found" in str(exc).lower() else str(exc)) from exc
        items = mt5_profile_service.list_profiles(db, principal.scope)
        return {
            "deleted_id": profile_id,
            "items": items,
            "active_profile": next((item for item in items if item.get("is_active")), None),
            "encryption_ready": mt5_profile_service.encryption_ready,
        }

    # --- Mobile routes ---

    @router.get("/api/mobile/bootstrap")
    async def mobile_bootstrap(
        request: Request,
        session_context: Any = Depends(require_mobile_session),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, session_context["owner_id"]),
        }

    @router.get("/api/mobile/mt5/profiles")
    async def mobile_list_mt5_profiles(
        request: Request,
        session_context: Any = Depends(require_mobile_session),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, session_context["owner_id"]),
        }

    @router.post("/api/mobile/mt5/profiles")
    async def mobile_create_mt5_profile(
        request: Request,
        payload: Mt5ProfileCreateRequest,
        session_context: Any = Depends(require_mobile_session),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        owner_id = session_context["owner_id"]
        scope = _mobile_scope(session_context)
        _reject_caller_ownership(payload)
        _reject_mobile_viewer(session_context)
        create_payload = payload.model_copy(update={"set_active": False})
        profile = mt5_profile_service.create_profile(db, create_payload, scope)
        if payload.set_active:
            try:
                await mt5_profile_service.activate_runtime_profile(db, profile["id"], scope=scope)
                request.app.state.tenant_runtime.select_profile(db, scope, profile["id"])
            except (ValueError, PermissionError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, owner_id),
        }

    @router.post("/api/mobile/mt5/profiles/{profile_id}/activate")
    async def mobile_activate_mt5_profile(
        request: Request,
        profile_id: int,
        payload: OwnerScopedRequest,
        session_context: Any = Depends(require_mobile_session),
        db: Any = Depends(database_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        owner_id = session_context["owner_id"]
        scope = _mobile_scope(session_context)
        _reject_caller_ownership(payload)
        _reject_mobile_viewer(session_context)
        try:
            await mt5_profile_service.activate_runtime_profile(db, profile_id, scope=scope)
            request.app.state.tenant_runtime.select_profile(db, scope, profile_id)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, owner_id),
        }

    @router.get("/api/mobile/mt5/snapshot")
    async def mobile_mt5_snapshot(
        request: Request,
        market_data_symbol: str | None = None,
        session_context: Any = Depends(require_mobile_session),
        db: Any = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        mt5_profile_service: Any = Depends(profile_dependency),
    ) -> dict[str, Any]:
        owner_id = session_context["owner_id"]
        scope = _mobile_scope(session_context)
        preview_settings = request.app.state.settings.model_copy()
        active_profile = mt5_profile_service.apply_active_profile(
            db,
            runtime_settings=preview_settings,
            scope=scope,
        )
        symbol_override = (market_data_symbol or "").strip() or None

        try:
            if hasattr(trading_service, "build_snapshot_with_runtime_settings"):
                snapshot = await trading_service.build_snapshot_with_runtime_settings(
                    db,
                    preview_settings,
                    market_data_symbol=symbol_override,
                )
            else:
                preview_trading_service = TradingService(preview_settings)
                snapshot = await (
                    preview_trading_service.build_snapshot_for_symbol(db, symbol_override)
                    if symbol_override
                    else preview_trading_service.build_snapshot(db)
                )
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Could not load the MT5 snapshot.") from exc

        return {
            "auth": session_context,
            "runtime_source": "active_profile" if active_profile else "env",
            "active_profile": active_profile,
            "mt5_runtime": {
                "symbol": preview_settings.mt5_symbol,
                "symbols": preview_settings.effective_mt5_symbols,
                "volume_lots": preview_settings.mt5_volume_lots,
                "has_credentials": preview_settings.has_mt5_credentials,
            },
            "snapshot": {
                "symbol": snapshot.symbol,
                "signal_symbol": snapshot.signal_symbol,
                "execution_symbol": snapshot.execution_symbol,
                "market_data_symbol": snapshot.market_data_symbol,
                "market_data_provider": snapshot.market_data_provider,
                "latest_price": snapshot.latest_price,
                "rsi": snapshot.rsi,
                "position_quantity": snapshot.position_quantity,
                "suggested_action": snapshot.suggested_action,
                "strategy_vote_action": snapshot.strategy_vote_action,
                "confidence": snapshot.confidence,
                "stop_loss": snapshot.stop_loss,
                "take_profit": snapshot.take_profit,
                "regime": snapshot.regime,
                "strategies": snapshot.strategy_names,
            },
        }

    # --- Mobile auth routes ---

    @router.post("/api/mobile/auth/register")
    async def mobile_register(
        request: Request,
        payload: MobileAuthRegisterRequest,
        db: Any = Depends(database_dependency),
        mobile_auth_service: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        if not request.app.state.settings.saas_registration_enabled:
            raise HTTPException(status_code=403, detail="Public registration is disabled.")
        invite_code = request.headers.get("X-Invite-Code") or request.headers.get("X-Registration-Invite")
        rate_key = request.app.state.auth_rate_limiter.retry_after_seconds(db, "register:" + payload.email)
        if rate_key is not None:
            raise HTTPException(status_code=429, detail=f"Too many register attempts. Retry in {rate_key} seconds.")
        try:
            if request.app.state.settings.saas_registration_invite_required:
                result = mobile_auth_service.register_user(
                    db, payload, invite_code=invite_code, invite_required=True,
                )
            else:
                result = mobile_auth_service.register_user(db, payload)
        except ValueError as exc:
            request.app.state.auth_rate_limiter.record_failure(db, "register:" + payload.email)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        request.app.state.auth_rate_limiter.reset(db, "register:" + payload.email)
        return result

    @router.post("/api/mobile/auth/login")
    async def mobile_login(
        request: Request,
        payload: MobileAuthLoginRequest,
        db: Any = Depends(database_dependency),
        mobile_auth_service: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        rate_key = request.app.state.auth_rate_limiter.retry_after_seconds(db, "login:" + payload.email)
        if rate_key is not None:
            raise HTTPException(status_code=429, detail=f"Too many login attempts. Retry in {rate_key} seconds.")
        try:
            result = mobile_auth_service.login_user(db, payload)
        except ValueError as exc:
            request.app.state.auth_rate_limiter.record_failure(db, "login:" + payload.email)
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        request.app.state.auth_rate_limiter.reset(db, "login:" + payload.email)
        return result

    @router.get("/api/mobile/auth/session")
    async def mobile_session_status(
        session_context: Any = Depends(require_mobile_session),
    ) -> dict[str, Any]:
        return session_context

    @router.post("/api/mobile/auth/logout")
    async def mobile_logout(
        token: str = Depends(__import__("app.api.dependencies", fromlist=["_extract_session_token"])._extract_session_token),
        db: Any = Depends(database_dependency),
        mobile_auth_service: Any = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        try:
            session = mobile_auth_service.revoke_session(db, token)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"session": session, "revoked": True}

    # --- Tenant routes ---

    @router.get("/api/tenant/runtime")
    async def tenant_runtime_state(
        request: Request,
        principal: Any = Depends(require_current_principal),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        return request.app.state.tenant_runtime.get_state(db, principal.scope)

    @router.get("/api/tenant/commands")
    async def tenant_commands(
        request: Request,
        limit: int = Query(default=100, ge=1, le=200),
        principal: Any = Depends(require_current_principal),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"items": request.app.state.tenant_runtime.list_commands(db, principal.scope, limit)}

    @router.post("/api/tenant/commands")
    async def create_tenant_command(
        request: Request,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    ) -> dict[str, Any]:
        payload = await request.json()
        command_type = str(payload.pop("command_type", ""))
        # Emergency halt, pair and volume changes stay ungated: a halt must
        # never depend on a plan, and a plan must never trap risk.
        feature_for_command = {"RUN_CYCLE": "exec.paper", "SET_AUTOMATION": "exec.auto"}
        feature = feature_for_command.get(command_type)
        if feature:
            require_write_allowed(db, principal.scope)
            require_feature(db, principal.scope, feature)
        run_credit = None
        if command_type == "RUN_CYCLE":
            run_credit = cost_for("paper_cycle_run")
            if bucket_row(db, principal.scope, run_credit.bucket) is not None:
                require_credits(db, principal.scope, run_credit.bucket, run_credit.cost)
        automation_credit = None
        if command_type == "SET_AUTOMATION" and bool(payload.get("enabled", False)):
            automation_credit = cost_for("automation_tick")
            if bucket_row(db, principal.scope, automation_credit.bucket) is not None:
                require_credits(db, principal.scope, automation_credit.bucket, automation_credit.cost)
        try:
            result = request.app.state.tenant_runtime.enqueue(db, principal.scope, command_type, payload, x_idempotency_key)
            if run_credit is not None and bucket_row(db, principal.scope, run_credit.bucket) is not None:
                consume_credits(db, principal.scope, run_credit.bucket, run_credit.cost, "paper_cycle_run")
            if automation_credit is not None and bucket_row(db, principal.scope, automation_credit.bucket) is not None:
                consume_credits(db, principal.scope, automation_credit.bucket, automation_credit.cost, "automation_tick")
            return result
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/tenant/favorite-symbols")
    async def tenant_favorite_symbols(
        request: Request,
        principal: Any = Depends(require_current_principal),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"symbols": request.app.state.tenant_runtime.get_favorite_symbols(db, principal.scope)}

    @router.post("/api/tenant/favorite-symbols")
    async def set_tenant_favorite_symbols(
        request: Request,
        principal: Any = Depends(require_csrf),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        symbols = payload.get("symbols", [])
        if not isinstance(symbols, list):
            raise HTTPException(status_code=422, detail="symbols must be a list")
        return {"symbols": request.app.state.tenant_runtime.set_favorite_symbols(db, principal.scope, symbols)}

    # --- FVG sell setup condition (per tenant) ---

    @router.get("/api/fvg-sell-setup/settings")
    async def fvg_sell_setup_settings(
        request: Request,
        principal: Any = Depends(require_current_principal),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        enabled = request.app.state.tenant_runtime.get_fvg_sell_setup_enabled(db, principal.scope)
        return {"enabled": enabled}

    @router.post("/api/fvg-sell-setup/settings")
    async def set_fvg_sell_setup_settings(
        request: Request,
        principal: Any = Depends(require_write_role),
        db: Any = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        enabled = bool(payload.get("enabled", False))
        saved = request.app.state.tenant_runtime.set_fvg_sell_setup_enabled(db, principal.scope, enabled)
        return {"enabled": saved}

    return router
