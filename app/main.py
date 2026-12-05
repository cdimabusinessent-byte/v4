from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.config import Settings, get_settings
from app.api.operations import build_operations_router
from app.api.dashboard import build_dashboard_router
from app.api.positions import build_positions_router
from app.api.research import build_research_router
from app.database import SessionLocal, ensure_database_schema, get_db
from app.models import TenantAuditEvent, TenantPrivacyRequest
from app.schemas import EmergencyStopUpdateRequest, MLPredictRequest, MLTrainRequest, MobileAuthLoginRequest, MobileAuthRegisterRequest, Mt5ProfileActivateRequest, Mt5ProfileCreateRequest, OwnerScopedRequest, ProAnalysisExecuteRequest, ProAnalysisRequest, ResearchIngestRequest, StrategyLifecycleTransitionRequest, StrategyScorecardCreateRequest
from app.services.auth import MobileAuthService
from app.services.dashboard import DashboardService
from app.services.observability import ObservabilityStore
from app.services.operations import OperationsService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.pro_analysis import ProfessionalAnalysisService
from app.services.rate_limit import AuthRateLimiter
from app.services.research_validation import ResearchValidationService
from app.services.risk_controls import EmergencyStopService
from app.services.telegram import TelegramNotifier
from app.services.tenancy import CurrentPrincipal, TenantScope, record_tenant_audit
from app.services.tenant_runtime import TenantRuntimeService
from app.services.trading import TradingService
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle


templates = Jinja2Templates(directory="app/templates")
logger = logging.getLogger("beacon.bot")


def _log_event(event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    logger.info(json.dumps(payload, default=str))


def build_bot_state(settings: Settings) -> dict[str, Any]:
    if settings.can_place_live_orders:
        mode = "LIVE_ARMED" if settings.live_trading_enabled else "LIVE_DISARMED"
    else:
        mode = "DRY_RUN"

    return {
        "last_run": None,
        "last_result": None,
        "last_error": None,
        "mode": mode,
        "auto_trading_enabled": False,
        "live_trading_armed": settings.live_trading_armed,
        "selected_execution_symbols": [],
        "pro_analysis_overlap_enabled": not settings.pro_analysis_execution_disable_overlap,
        "startup_self_check": None,
        "reconciliation_last_run": None,
        "reconciliation_last_error": None,
    }


def build_snapshot_error_message(exc: Exception) -> str:
    detail = str(exc).strip() or exc.__class__.__name__
    return f"Could not load live market data: {detail}"


def build_mt5_position_fallback(settings: Settings) -> dict[str, int | None]:
    return {
        "active_positions": None,
        "cap": max(0, int(settings.risk_mt5_max_active_positions)),
    }


def should_defer_mt5_startup_checks(settings: Settings) -> bool:
    uses_mt5 = settings.effective_execution_provider == "mt5" or settings.effective_market_data_provider == "mt5"
    return uses_mt5 and settings.live_trading_enabled and not settings.mt5_eager_startup_checks_enabled


def build_deferred_mt5_startup_state() -> dict[str, str]:
    return {
        "status": "skipped",
        "reason": "mt5_startup_checks_deferred",
        "error": "MT5 terminal checks were deferred so the frontend can load while the terminal reconnects.",
    }


def has_deferred_mt5_startup(request: Request) -> bool:
    startup_self_check = getattr(request.app.state, "bot_state", {}).get("startup_self_check") or {}
    return startup_self_check.get("reason") == "mt5_startup_checks_deferred"


def mark_mt5_runtime_ready(request: Request, profile: dict[str, Any] | None = None) -> None:
    bot_state = getattr(request.app.state, "bot_state", None)
    if not isinstance(bot_state, dict):
        return

    profile_id = None
    if isinstance(profile, dict):
        profile_id = profile.get("id")

    ready_state = {
        "status": "ready",
        "reason": "runtime_profile_activated",
        "profile_id": profile_id,
        "error": None,
    }
    bot_state["startup_self_check"] = ready_state
    bot_state["startup_reconciliation"] = ready_state.copy()
    bot_state["last_error"] = None


def serialize_snapshot(snapshot: Any) -> dict[str, Any]:
    return {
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
        "regime": snapshot.regime,
        "strategies": snapshot.strategy_names,
    }


async def build_runtime_activation_snapshot(
    db: Session,
    trading_service: TradingService,
    settings: Settings,
) -> dict[str, Any]:
    if hasattr(trading_service, "build_snapshot_with_runtime_settings"):
        snapshot = await trading_service.build_snapshot_with_runtime_settings(
            db,
            settings,
            market_data_symbol=settings.mt5_symbol,
        )
    else:
        snapshot = await trading_service.build_snapshot(db)
    return serialize_snapshot(snapshot)


async def load_mt5_position_status(settings: Settings, trading_service: TradingService) -> dict[str, int | None]:
    cap = max(0, int(settings.risk_mt5_max_active_positions))
    if settings.effective_execution_provider != "mt5":
        return {"active_positions": None, "cap": cap}

    try:
        active = int(await trading_service.mt5.get_active_positions_count())
    except Exception:
        active = None
    return {"active_positions": active, "cap": cap}


async def load_mt5_symbol_readiness(settings: Settings, trading_service: TradingService) -> list[dict[str, Any]]:
    if settings.effective_execution_provider != "mt5":
        return []

    readiness: list[dict[str, Any]] = []
    for symbol in settings.effective_mt5_symbols:
        try:
            payload = await trading_service.mt5.check_auto_execution_ready(symbol)
            readiness.append(
                {
                    "symbol": symbol,
                    "ready": bool(payload.get("ready", False)),
                    "retcode": payload.get("retcode"),
                    "comment": payload.get("comment", ""),
                    "error": None,
                }
            )
        except Exception as exc:
            readiness.append(
                {
                    "symbol": symbol,
                    "ready": False,
                    "retcode": None,
                    "comment": "",
                    "error": str(exc),
                }
            )
    return readiness


def load_mt5_live_order_toggle_states(settings: Settings, trading_service: TradingService) -> list[dict[str, Any]]:
    if settings.effective_execution_provider != "mt5":
        return []
    if not hasattr(trading_service, "get_mt5_live_order_toggle_states"):
        return []
    return trading_service.get_mt5_live_order_toggle_states()


def parse_symbol_list(raw_symbols: str | None) -> list[str]:
    if not raw_symbols:
        return []
    return [item.strip() for item in raw_symbols.split(",") if item.strip()]


def enforce_write_access(
    request: Request,
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> None:
    settings: Settings = request.app.state.settings
    client_host = request.client.host if request.client else ""

    if client_host not in settings.effective_control_allowed_ips:
        raise HTTPException(status_code=403, detail="Write access denied for this client IP.")

    if settings.control_api_key_is_configured and x_control_key != settings.control_api_key:
        raise HTTPException(status_code=401, detail="Invalid control API key.")


def enforce_operator_access(
    request: Request,
    x_control_key: str | None = Header(default=None, alias="X-Control-Key"),
) -> None:
    enforce_write_access(request, x_control_key)


def _build_auth_rate_limit_key(request: Request, action: str, identifier: str | None = None) -> str:
    client_host = request.client.host if request.client else "unknown"
    normalized_identifier = (identifier or "").strip().lower() or "anonymous"
    return f"{action}:{client_host}:{normalized_identifier}"


def _owner_uses_process_runtime(settings: Settings, owner_id: str | None) -> bool:
    return (owner_id or "").strip() == settings.mt5_runtime_owner_id


def _configure_http_middleware(app: FastAPI, settings: Settings) -> None:
    if settings.https_redirect_enabled:
        app.add_middleware(HTTPSRedirectMiddleware)

    if settings.effective_trusted_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.effective_trusted_hosts)

    if settings.gzip_minimum_size > 0:
        app.add_middleware(GZipMiddleware, minimum_size=max(100, int(settings.gzip_minimum_size)))

    if settings.effective_cors_allowed_origins or settings.cors_allowed_origin_regex.strip():
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.effective_cors_allowed_origins,
            allow_origin_regex=settings.cors_allowed_origin_regex.strip() or None,
            allow_credentials=settings.cors_allow_credentials,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "X-Session-Token", "X-Idempotency-Key", "X-Request-Id"],
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_saas_configuration()
    ensure_database_schema()
    startup_runtime_ready = True
    app.state.settings = settings
    app.state.trading_service = TradingService(settings)
    app.state.strategy_governance = StrategyGovernanceService(settings)
    app.state.research_validation = ResearchValidationService(app.state.strategy_governance)
    app.state.emergency_stop = EmergencyStopService()
    app.state.bot_state = build_bot_state(settings)
    if hasattr(app.state.trading_service, "get_selected_execution_symbols"):
        app.state.bot_state["selected_execution_symbols"] = app.state.trading_service.get_selected_execution_symbols()
    app.state.bot_task = None
    app.state.reconcile_task = None
    app.state.telegram_notifier = TelegramNotifier(settings)
    app.state.observability = ObservabilityStore()
    app.state.operations = OperationsService()
    app.state.tenant_runtime = TenantRuntimeService()
    app.state.mt5_profile_service = Mt5ProfileService(settings)
    app.state.mobile_auth_service = MobileAuthService(
        session_days=settings.mobile_session_days,
        max_active_sessions_per_user=settings.mobile_max_active_sessions_per_user,
        revoked_retention_days=settings.mobile_session_retention_days,
    )
    app.state.auth_rate_limiter = AuthRateLimiter(
        max_attempts=settings.mobile_auth_rate_limit_max_attempts,
        window_seconds=settings.mobile_auth_rate_limit_window_seconds,
    )

    db = SessionLocal()
    try:
        catalog = app.state.trading_service.get_strategy_catalog() if hasattr(app.state.trading_service, "get_strategy_catalog") else []
        app.state.strategy_governance.ensure_registry(db, catalog)
        if hasattr(app.state.trading_service, "apply_strategy_governance"):
            app.state.trading_service.apply_strategy_governance(app.state.strategy_governance.active_strategy_ids(db))
        # SaaS account selection is consumed by isolated workers. The web process
        # must never load a user's MT5 credentials into process-global settings.
        app.state.active_mt5_profile = None
    finally:
        db.close()

    if should_defer_mt5_startup_checks(settings):
        startup_runtime_ready = False
        deferred_state = build_deferred_mt5_startup_state()
        existing_self_check = app.state.bot_state.get("startup_self_check")
        if not existing_self_check or existing_self_check.get("reason") != "invalid_mt5_runtime_profile":
            app.state.bot_state["startup_self_check"] = deferred_state
        app.state.bot_state["startup_reconciliation"] = deferred_state.copy()
        app.state.bot_state["last_error"] = (
            (app.state.bot_state.get("startup_self_check") or {}).get("error")
            or deferred_state["error"]
        )
        _log_event("startup_mt5_checks_deferred", execution_provider=settings.effective_execution_provider)
    else:
        if settings.live_trading_enabled and settings.startup_self_check_required:
            db = SessionLocal()
            try:
                app.state.bot_state["startup_self_check"] = await app.state.trading_service.run_startup_self_check(db)
            except Exception as exc:
                startup_runtime_ready = False
                detail = str(exc).strip() or exc.__class__.__name__
                app.state.bot_state["startup_self_check"] = {
                    "status": "failed",
                    "reason": "invalid_mt5_runtime_credentials",
                    "error": detail,
                }
                app.state.bot_state["last_error"] = detail
                _log_event("startup_self_check_failed", error=detail)
            finally:
                db.close()

        if settings.live_trading_enabled:
            db = SessionLocal()
            try:
                app.state.bot_state["startup_reconciliation"] = await app.state.trading_service.hydrate_authoritative_state(db)
            except Exception as exc:
                startup_runtime_ready = False
                detail = str(exc).strip() or exc.__class__.__name__
                app.state.bot_state["startup_reconciliation"] = {
                    "status": "failed",
                    "reason": "invalid_mt5_runtime_credentials",
                    "error": detail,
                }
                app.state.bot_state["reconciliation_last_error"] = detail
                app.state.bot_state["last_error"] = detail
                _log_event("startup_reconciliation_failed", error=detail)
            finally:
                db.close()

    if startup_runtime_ready and app.state.bot_state.get("auto_trading_enabled") and (not settings.can_place_live_orders or settings.live_trading_enabled):
        app.state.bot_task = asyncio.create_task(_background_trading_loop(app))

    if startup_runtime_ready and settings.reconciliation_enabled and settings.live_trading_enabled:
        app.state.reconcile_task = asyncio.create_task(_background_reconciliation_loop(app))

    try:
        yield
    finally:
        bot_task = app.state.bot_task
        if bot_task:
            bot_task.cancel()
            with suppress(asyncio.CancelledError):
                await bot_task
        reconcile_task = app.state.reconcile_task
        if reconcile_task:
            reconcile_task.cancel()
            with suppress(asyncio.CancelledError):
                await reconcile_task


async def _background_trading_loop(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    observability: ObservabilityStore = app.state.observability
    previous_cycle_started = monotonic()
    while True:
        cycle_started = monotonic()
        if cycle_started - previous_cycle_started > (settings.poll_interval_seconds * 1.5):
            observability.increment("bot_missed_cycles_total")
            _log_event("missed_cycle_detected", elapsed_seconds=cycle_started - previous_cycle_started)
        previous_cycle_started = cycle_started

        db = SessionLocal()
        try:
            result = await app.state.trading_service.run_auto_cycle(db)
            app.state.bot_state["last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["last_result"] = result
            app.state.bot_state["last_error"] = None
            observability.increment("bot_cycles_total")
            observability.touch_cycle()
            _log_event("trading_cycle_ok", mode=result.get("mode", "single"))

            if isinstance(result, dict) and result.get("execution_block"):
                block = str(result.get("execution_block", "")).lower()
                if "spread" in block:
                    observability.increment("bot_spread_blowouts_total")
                if "drawdown" in block:
                    observability.increment("bot_drawdown_blocks_total")
                if "rejected" in block:
                    observability.increment("bot_order_rejects_total")

            notifier: TelegramNotifier | None = getattr(app.state, "telegram_notifier", None)
            if notifier and settings.telegram_enabled:
                await notifier.send_cycle_summary(result)
        except Exception as exc:  # pragma: no cover - safety net for the loop
            app.state.bot_state["last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["last_error"] = str(exc)
            observability.increment("bot_cycle_failures_total")
            _log_event("trading_cycle_failed", error=str(exc))
        finally:
            db.close()
        await asyncio.sleep(settings.poll_interval_seconds)


async def _background_reconciliation_loop(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    observability: ObservabilityStore = app.state.observability
    while True:
        db = SessionLocal()
        try:
            result = await app.state.trading_service.reconcile_broker_state(db)
            app.state.bot_state["reconciliation_last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["reconciliation_last_error"] = None
            app.state.bot_state["reconciliation_last_result"] = result
            observability.increment("bot_reconciliation_runs_total")
            observability.touch_reconciliation()
            _log_event("reconciliation_ok", provider=result.get("provider"), status=result.get("status"))
        except Exception as exc:  # pragma: no cover - safety net for the loop
            app.state.bot_state["reconciliation_last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["reconciliation_last_error"] = str(exc)
            observability.increment("bot_reconciliation_failures_total")
            _log_event("reconciliation_failed", error=str(exc))
        finally:
            db.close()
        await asyncio.sleep(max(15, settings.reconciliation_interval_seconds))


def get_trading_service(request: Request) -> TradingService:
    return request.app.state.trading_service


def get_mt5_profile_service(request: Request) -> Mt5ProfileService:
    return request.app.state.mt5_profile_service


def get_mobile_auth_service(request: Request) -> MobileAuthService:
    return request.app.state.mobile_auth_service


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


def require_current_principal(
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> CurrentPrincipal:
    settings: Settings = request.app.state.settings
    raw_token = (x_session_token or "").strip()
    if not raw_token and (authorization or "").lower().startswith("bearer "):
        raw_token = (authorization or "")[7:].strip()
    if not raw_token:
        raw_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")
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


def require_csrf(
    request: Request,
    principal: CurrentPrincipal = Depends(require_current_principal),
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> CurrentPrincipal:
    settings: Settings = request.app.state.settings
    cookie_token = request.cookies.get(settings.saas_cookie_name, "").strip()
    if not cookie_token:
        # Bearer-authenticated native clients are not vulnerable to browser CSRF.
        return principal
    expected = _csrf_token(settings, cookie_token)
    if not x_csrf_token or not hmac.compare_digest(expected, x_csrf_token.strip()):
        raise HTTPException(status_code=403, detail="CSRF validation failed.")
    return principal


def _reject_caller_ownership(payload: OwnerScopedRequest | Mt5ProfileCreateRequest) -> None:
    # Deprecated ownership fields are intentionally ignored. Authorization is
    # derived exclusively from CurrentPrincipal, so spoofed values have no effect.
    return None


def _build_mobile_profile_contract(
    request: Request,
    db: Session,
    mt5_profile_service: Mt5ProfileService,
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
    response = JSONResponse(
        {
            "user": result["user"],
            "csrf_token": _csrf_token(settings, raw_token),
            "expires_at": result["session"]["expires_at"],
        }
    )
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


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory="app/static"), name="static")
    app.include_router(
        build_dashboard_router(
            operator_dependency=require_current_principal,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
            profile_dependency=get_mt5_profile_service,
        )
    )
    app.include_router(
        build_operations_router(
            operator_dependency=enforce_operator_access,
            write_dependency=enforce_write_access,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_research_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_positions_router(
            write_dependency=require_csrf,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    _configure_http_middleware(app, settings)

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "settings": request.app.state.settings})

    @app.post("/api/auth/register")
    async def web_register(
        request: Request,
        payload: MobileAuthRegisterRequest,
        db: Session = Depends(get_db),
        auth: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        if not request.app.state.settings.saas_registration_enabled:
            raise HTTPException(status_code=403, detail="Public registration is disabled.")
        try:
            result = auth.register_user(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _web_session_response(request, result)

    @app.post("/api/auth/login")
    async def web_login(
        request: Request,
        payload: MobileAuthLoginRequest,
        db: Session = Depends(get_db),
        auth: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        limiter: AuthRateLimiter = request.app.state.auth_rate_limiter
        key = _build_auth_rate_limit_key(request, "web-login", payload.email)
        limiter.check(db, key)
        try:
            result = auth.login_user(db, payload)
        except ValueError as exc:
            limiter.record_failure(db, key)
            raise HTTPException(status_code=401, detail="Invalid email or password.") from exc
        limiter.reset(db, key)
        return _web_session_response(request, result)

    @app.post("/api/auth/logout")
    async def web_logout(
        request: Request,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        auth: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> JSONResponse:
        raw_token = request.cookies.get(request.app.state.settings.saas_cookie_name, "")
        if raw_token:
            auth.revoke_session(db, raw_token)
        response = JSONResponse({"status": "logged_out"})
        response.delete_cookie(request.app.state.settings.saas_cookie_name, path="/")
        return response

    @app.get("/api/me")
    async def current_user(principal: CurrentPrincipal = Depends(require_current_principal)) -> dict[str, Any]:
        return {
            "user_id": principal.user_public_id,
            "email": principal.email,
            "display_name": principal.display_name,
            "role": principal.role,
        }

    @app.get("/api/me/sessions")
    async def current_user_sessions(
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
        auth: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        return {"items": auth.list_sessions(db, principal)}

    @app.post("/api/me/sessions/revoke-others")
    async def revoke_other_sessions(
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        auth: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        return {"revoked": auth.revoke_all_sessions(db, principal, except_session_id=principal.session_id)}

    @app.get("/api/me/audit")
    async def current_user_audit(
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from sqlalchemy import select
        rows = db.scalars(select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == principal.tenant_id).order_by(TenantAuditEvent.created_at.desc()).limit(200)).all()
        return {"items": [{"action": row.action, "resource_type": row.resource_type, "resource_id": row.resource_id, "result": row.result, "request_id": row.request_id, "created_at": row.created_at.isoformat()} for row in rows]}

    @app.post("/api/me/privacy-requests")
    async def create_privacy_request(
        request: Request,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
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

    @app.get("/api/me/privacy-requests")
    async def list_privacy_requests(
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from sqlalchemy import select
        rows = db.scalars(select(TenantPrivacyRequest).where(TenantPrivacyRequest.tenant_id == principal.tenant_id, TenantPrivacyRequest.requested_by_user_id == principal.user_id).order_by(TenantPrivacyRequest.requested_at.desc())).all()
        return {"items": [{"id": row.id, "request_type": row.request_type, "status": row.status, "requested_at": row.requested_at.isoformat(), "completed_at": row.completed_at.isoformat() if row.completed_at else None} for row in rows]}

    @app.get("/api/tenant/runtime")
    async def tenant_runtime_state(
        request: Request,
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        return request.app.state.tenant_runtime.get_state(db, principal.scope)

    @app.get("/api/tenant/commands")
    async def tenant_commands(
        request: Request,
        limit: int = Query(default=100, ge=1, le=200),
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        return {"items": request.app.state.tenant_runtime.list_commands(db, principal.scope, limit)}

    @app.post("/api/tenant/commands")
    async def create_tenant_command(
        request: Request,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    ) -> dict[str, Any]:
        payload = await request.json()
        command_type = str(payload.pop("command_type", ""))
        try:
            return request.app.state.tenant_runtime.enqueue(db, principal.scope, command_type, payload, x_idempotency_key)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/legacy-dashboard", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard(
        request: Request,
        _: None = Depends(enforce_operator_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> HTMLResponse:
        snapshot = None
        snapshot_error = None
        symbol_indications: list[dict[str, Any]] = []
        strategy_catalog = trading_service.get_strategy_catalog() if hasattr(trading_service, "get_strategy_catalog") else []
        settings: Settings = request.app.state.settings
        if has_deferred_mt5_startup(request):
            snapshot_error = str(request.app.state.bot_state.get("last_error") or build_deferred_mt5_startup_state()["error"])
        else:
            try:
                snapshot = await trading_service.build_snapshot(db)
            except Exception as exc:
                snapshot_error = build_snapshot_error_message(exc)
                request.app.state.bot_state["last_error"] = snapshot_error

        local_mt5_contract = _build_mobile_profile_contract(request, db, mt5_profile_service, "local")
        dashboard_mt5_symbols = local_mt5_contract["mt5_runtime"]["symbols"] or settings.effective_mt5_symbols
        dashboard_mt5_primary_symbol = local_mt5_contract["mt5_runtime"]["symbol"] or settings.mt5_symbol
        mt5_position_status = build_mt5_position_fallback(settings)
        mt5_symbol_readiness: list[dict[str, Any]] = []
        mt5_live_order_toggles = load_mt5_live_order_toggle_states(settings, trading_service)
        if snapshot_error is None:
            mt5_position_status = await load_mt5_position_status(settings, trading_service)
            mt5_symbol_readiness = await load_mt5_symbol_readiness(settings, trading_service)

        if snapshot_error is None and settings.effective_market_data_provider == "mt5" and hasattr(trading_service, "build_snapshot_for_symbol"):
            for symbol in dashboard_mt5_symbols:
                try:
                    symbol_snapshot = await trading_service.build_snapshot_for_symbol(db, symbol)
                    symbol_indications.append(
                        {
                            "symbol": symbol,
                            "latest_price": symbol_snapshot.latest_price,
                            "rsi": symbol_snapshot.rsi,
                            "suggested_action": symbol_snapshot.suggested_action,
                            "strategy_vote_action": symbol_snapshot.strategy_vote_action,
                            "position_quantity": symbol_snapshot.position_quantity,
                            "confidence": symbol_snapshot.confidence,
                            "regime": symbol_snapshot.regime,
                            "stop_loss": symbol_snapshot.stop_loss,
                            "take_profit": symbol_snapshot.take_profit,
                            "pro_analysis_gate_blocked": symbol_snapshot.pro_analysis_gate_blocked,
                            "pro_analysis_gate_reasons": symbol_snapshot.pro_analysis_gate_reasons,
                            "pro_analysis_vote_action": symbol_snapshot.pro_analysis_vote_action,
                            "pro_analysis_final_action": symbol_snapshot.pro_analysis_final_action,
                            "pro_analysis_session_name": symbol_snapshot.pro_analysis_session_name,
                            "pro_analysis_rr": symbol_snapshot.pro_analysis_rr,
                            "strategies": symbol_snapshot.strategy_names,
                            "strategy_details": symbol_snapshot.strategy_details,
                            "error": None,
                        }
                    )
                except Exception as exc:
                    symbol_indications.append(
                        {
                            "symbol": symbol,
                            "latest_price": None,
                            "rsi": None,
                            "suggested_action": "N/A",
                            "position_quantity": None,
                            "confidence": None,
                            "regime": None,
                            "stop_loss": None,
                            "take_profit": None,
                            "strategies": [],
                            "strategy_details": [],
                            "error": str(exc),
                        }
                    )

        selected_execution_symbols = (
            trading_service.get_selected_execution_symbols()
            if hasattr(trading_service, "get_selected_execution_symbols")
            else list(dashboard_mt5_symbols)
        )

        trades = trading_service.list_recent_trades(db)
        mt5_profiles = mt5_profile_service.list_profiles(db, TenantScope(tenant_id="local"))
        institutional_context = DashboardService.institutional_context(db, request.app.state)
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={
                "settings": settings,
                "bot_state": request.app.state.bot_state,
                "snapshot": snapshot,
                "snapshot_error": snapshot_error,
                "symbol_indications": symbol_indications,
                "strategy_catalog": strategy_catalog,
                "trades": trades,
                "mt5_active_positions": mt5_position_status["active_positions"],
                "mt5_active_positions_cap": mt5_position_status["cap"],
                "mt5_symbol_readiness": mt5_symbol_readiness,
                "mt5_live_order_toggles": mt5_live_order_toggles,
                "mt5_profiles": mt5_profiles,
                "mt5_profile_encryption_ready": mt5_profile_service.encryption_ready,
                "dashboard_mt5_symbols": dashboard_mt5_symbols,
                "dashboard_mt5_primary_symbol": dashboard_mt5_primary_symbol,
                "selected_execution_symbols": selected_execution_symbols,
                "symbol_execution_volumes": (
                    trading_service.get_symbol_execution_volumes()
                    if hasattr(trading_service, "get_symbol_execution_volumes")
                    else {}
                ),
                **institutional_context,
            },
        )

    @app.post("/api/bot/pairs")
    async def set_execution_pairs(
        request: Request,
        _: None = Depends(enforce_write_access),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        payload = await request.json()
        raw_symbols = payload.get("symbols", [])
        if not isinstance(raw_symbols, list):
            raise HTTPException(status_code=400, detail="'symbols' must be an array of currency pairs.")

        try:
            if hasattr(trading_service, "set_selected_execution_symbols"):
                selected_symbols = trading_service.set_selected_execution_symbols(raw_symbols)
            else:
                selected_symbols = [str(item).strip() for item in raw_symbols if str(item).strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        request.app.state.bot_state["selected_execution_symbols"] = selected_symbols
        return {
            "selected_symbols": selected_symbols,
            "available_symbols": (
                trading_service.get_available_execution_symbols()
                if hasattr(trading_service, "get_available_execution_symbols")
                else selected_symbols
            ),
            "message": "Execution pairs updated. Beacon will stay idle until you start it or run it manually.",
        }

    @app.post("/api/bot/pair-volume")
    async def set_execution_pair_volume(
        request: Request,
        _: None = Depends(enforce_write_access),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        payload = await request.json()
        symbol = str(payload.get("symbol", "")).strip()
        if not symbol:
            raise HTTPException(status_code=400, detail="'symbol' is required.")
        try:
            volume_lots = float(payload.get("volume_lots"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="'volume_lots' must be numeric.") from exc

        try:
            updated = (
                trading_service.set_symbol_execution_volume(symbol, volume_lots)
                if hasattr(trading_service, "set_symbol_execution_volume")
                else {"symbol": symbol, "volume_lots": volume_lots}
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "updated": updated,
            "symbol_execution_volumes": (
                trading_service.get_symbol_execution_volumes()
                if hasattr(trading_service, "get_symbol_execution_volumes")
                else {symbol: volume_lots}
            ),
        }

    @app.post("/api/settings/pro-analysis-overlap")
    async def set_pro_analysis_overlap(
        request: Request,
        _: None = Depends(enforce_write_access),
    ) -> dict[str, Any]:
        payload = await request.json()
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=400, detail="'enabled' must be boolean.")

        request.app.state.settings.pro_analysis_execution_disable_overlap = not enabled
        request.app.state.bot_state["pro_analysis_overlap_enabled"] = enabled
        return {
            "overlap_enabled": enabled,
            "message": (
                "London/New York overlap execution enabled."
                if enabled else
                "London/New York overlap execution disabled."
            ),
        }

    @app.post("/api/bot/auto-trading")
    async def set_auto_trading(
        request: Request,
        _: None = Depends(enforce_write_access),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        payload = await request.json()
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=400, detail="'enabled' must be boolean.")

        selected_symbols = (
            trading_service.get_selected_execution_symbols()
            if hasattr(trading_service, "get_selected_execution_symbols")
            else []
        )
        if enabled and settings.effective_execution_provider == "mt5" and not selected_symbols:
            raise HTTPException(status_code=400, detail="Select at least one currency pair before starting auto trading.")

        request.app.state.bot_state["auto_trading_enabled"] = enabled
        request.app.state.bot_state["selected_execution_symbols"] = selected_symbols

        if enabled:
            startup_self_check = request.app.state.bot_state.get("startup_self_check") or {}
            if startup_self_check.get("status") == "failed" or startup_self_check.get("reason") == "invalid_mt5_runtime_profile":
                request.app.state.bot_state["auto_trading_enabled"] = False
                raise HTTPException(status_code=400, detail="Resolve the MT5 runtime issue before enabling auto trading.")
            if request.app.state.bot_task is None and (not settings.can_place_live_orders or settings.live_trading_enabled):
                request.app.state.bot_task = asyncio.create_task(_background_trading_loop(request.app))
        else:
            bot_task = request.app.state.bot_task
            if bot_task:
                bot_task.cancel()
                with suppress(asyncio.CancelledError):
                    await bot_task
            request.app.state.bot_task = None

        return {
            "auto_trading_enabled": request.app.state.bot_state["auto_trading_enabled"],
            "selected_symbols": selected_symbols,
        }

    @app.post("/api/bot/run")
    async def run_bot(
        request: Request,
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        try:
            if hasattr(trading_service, "run_auto_cycle"):
                result = await trading_service.run_auto_cycle(db, request_id=x_idempotency_key)
            else:
                result = await trading_service.run_cycle(db, request_id=x_idempotency_key)

            notifier: TelegramNotifier | None = getattr(request.app.state, "telegram_notifier", None)
            settings: Settings = request.app.state.settings
            if notifier and settings.telegram_enabled:
                await notifier.send_cycle_summary(result)
        except Exception as exc:
            request.app.state.bot_state["last_error"] = str(exc)
            request.app.state.bot_state["last_run"] = datetime.now(UTC).isoformat()
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        request.app.state.bot_state["last_result"] = result
        request.app.state.bot_state["last_run"] = datetime.now(UTC).isoformat()
        request.app.state.bot_state["last_error"] = None
        return result

    @app.post("/api/analysis/pro")
    async def run_professional_analysis(
        payload: ProAnalysisRequest,
        request: Request,
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        settings: Settings = request.app.state.settings
        service = ProfessionalAnalysisService(settings, trading_service.mt5, trading_service.strategy_engine)
        try:
            return await service.generate_report(
                symbols=payload.symbols,
                account_size=payload.account_size,
                risk_tolerance=payload.risk_tolerance,
                trading_style=payload.trading_style,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/analysis/pro/execute")
    async def execute_professional_analysis(
        payload: ProAnalysisExecuteRequest,
        request: Request,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        try:
            return await trading_service.run_professional_analysis_execution(
                db,
                symbol=payload.symbol,
                account_size=payload.account_size,
                risk_tolerance=payload.risk_tolerance,
                trading_style=payload.trading_style,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/status")
    async def get_status(
        request: Request,
        _: None = Depends(enforce_operator_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        settings: Settings = request.app.state.settings
        mt5_position_status = build_mt5_position_fallback(settings)
        mt5_symbol_readiness: list[dict[str, Any]] = []
        mt5_live_order_toggles = load_mt5_live_order_toggle_states(settings, trading_service)
        if has_deferred_mt5_startup(request):
            return {
                "bot_state": request.app.state.bot_state,
                "snapshot": None,
                "snapshot_error": str(request.app.state.bot_state.get("last_error") or build_deferred_mt5_startup_state()["error"]),
                "recent_trades": [trade.id for trade in trading_service.list_recent_trades(db, limit=5)],
                "mt5_active_positions": mt5_position_status["active_positions"],
                "mt5_active_positions_cap": mt5_position_status["cap"],
                "mt5_symbol_readiness": mt5_symbol_readiness,
                "mt5_live_order_toggles": mt5_live_order_toggles,
                "selected_execution_symbols": request.app.state.bot_state.get("selected_execution_symbols", []),
                "overlap_enabled": request.app.state.bot_state.get("pro_analysis_overlap_enabled", True),
            }
        try:
            snapshot = await trading_service.build_snapshot(db)
        except Exception as exc:
            observability: ObservabilityStore = request.app.state.observability
            observability.increment("bot_stale_market_data_total")
            return {
                "bot_state": request.app.state.bot_state,
                "snapshot": None,
                "snapshot_error": build_snapshot_error_message(exc),
                "recent_trades": [trade.id for trade in trading_service.list_recent_trades(db, limit=5)],
                "mt5_active_positions": mt5_position_status["active_positions"],
                "mt5_active_positions_cap": mt5_position_status["cap"],
                "mt5_symbol_readiness": mt5_symbol_readiness,
                "mt5_live_order_toggles": mt5_live_order_toggles,
                "selected_execution_symbols": request.app.state.bot_state.get("selected_execution_symbols", []),
                "overlap_enabled": request.app.state.bot_state.get("pro_analysis_overlap_enabled", True),
            }
        mt5_position_status = await load_mt5_position_status(settings, trading_service)
        mt5_symbol_readiness = await load_mt5_symbol_readiness(settings, trading_service)
        return {
            "bot_state": request.app.state.bot_state,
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
                "pro_analysis_gate_blocked": snapshot.pro_analysis_gate_blocked,
                "pro_analysis_gate_reasons": snapshot.pro_analysis_gate_reasons,
                "pro_analysis_vote_action": snapshot.pro_analysis_vote_action,
                "pro_analysis_final_action": snapshot.pro_analysis_final_action,
                "pro_analysis_session_name": snapshot.pro_analysis_session_name,
                "pro_analysis_session_allowed": snapshot.pro_analysis_session_allowed,
                "pro_analysis_quality_gate_passed": snapshot.pro_analysis_quality_gate_passed,
                "pro_analysis_rr": snapshot.pro_analysis_rr,
            },
            "strategy_configuration": trading_service.get_strategy_catalog() if hasattr(trading_service, "get_strategy_catalog") else [],
            "recent_trades": [trade.id for trade in trading_service.list_recent_trades(db, limit=5)],
            "mt5_active_positions": mt5_position_status["active_positions"],
            "mt5_active_positions_cap": mt5_position_status["cap"],
            "mt5_symbol_readiness": mt5_symbol_readiness,
            "mt5_live_order_toggles": mt5_live_order_toggles,
            "selected_execution_symbols": request.app.state.bot_state.get("selected_execution_symbols", []),
            "symbol_execution_volumes": (
                trading_service.get_symbol_execution_volumes()
                if hasattr(trading_service, "get_symbol_execution_volumes")
                else {}
            ),
            "overlap_enabled": request.app.state.bot_state.get("pro_analysis_overlap_enabled", True),
        }

    @app.get("/api/strategies/governance")
    async def strategy_governance(
        request: Request,
        _: None = Depends(enforce_operator_access),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        return {
            "lifecycle_stages": [stage.value for stage in StrategyLifecycle],
            "items": service.list_strategies(db),
        }

    @app.get("/api/risk/emergency-stop")
    async def get_emergency_stop(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        _: None = Depends(enforce_operator_access),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        return {"state": service.get_state(db), "events": service.list_events(db, limit=limit)}

    @app.post("/api/risk/emergency-stop")
    async def set_emergency_stop(
        payload: EmergencyStopUpdateRequest,
        request: Request,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        client_host = request.client.host if request.client else "unknown"
        actor = f"platform-operator@{client_host}"
        try:
            state = service.set_state(db, enabled=payload.enabled, reason=payload.reason, changed_by=actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state, "message": "Emergency entry halt updated; position-reducing exits remain allowed."}

    @app.post("/api/strategies/{strategy_id}/scorecards")
    async def create_strategy_scorecard(
        strategy_id: str,
        payload: StrategyScorecardCreateRequest,
        request: Request,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        try:
            scorecard = service.record_scorecard(
                db,
                strategy_id=strategy_id,
                evaluation_stage=StrategyLifecycle(payload.evaluation_stage.strip().upper()),
                strategy_returns=payload.strategy_returns,
                portfolio_returns=payload.portfolio_returns,
                candidate_weight=payload.candidate_weight,
                turnover=payload.turnover,
                transaction_costs=payload.transaction_costs,
                periods_per_year=payload.periods_per_year,
                metadata=payload.metadata,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"scorecard": scorecard}

    @app.post("/api/strategies/{strategy_id}/research-ingest")
    async def ingest_strategy_research(
        strategy_id: str,
        payload: ResearchIngestRequest,
        request: Request,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        try:
            result = await trading_service.run_backtest(
                history_limit=payload.history_limit,
                initial_balance=payload.initial_balance,
                market_data_symbol=payload.market_data_symbol,
            )
            return request.app.state.research_validation.ingest(
                db,
                strategy_id=strategy_id,
                stage=StrategyLifecycle(payload.evaluation_stage.strip().upper()),
                backtest_result=result,
                portfolio_returns=payload.portfolio_returns,
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/strategies/{strategy_id}/lifecycle")
    async def transition_strategy_lifecycle(
        strategy_id: str,
        payload: StrategyLifecycleTransitionRequest,
        request: Request,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        service: StrategyGovernanceService = request.app.state.strategy_governance
        try:
            item = service.transition(
                db,
                strategy_id=strategy_id,
                target=StrategyLifecycle(payload.target_stage.strip().upper()),
                reason=payload.reason,
            )
            if hasattr(trading_service, "apply_strategy_governance"):
                trading_service.apply_strategy_governance(service.active_strategy_ids(db))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": item}

    @app.post("/api/settings/mt5-live-order-symbol")
    async def set_mt5_live_order_symbol(
        request: Request,
        _: None = Depends(enforce_write_access),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        payload = await request.json()
        symbol = str(payload.get("symbol", "")).strip()
        if not symbol:
            raise HTTPException(status_code=400, detail="'symbol' is required.")

        enabled_raw = payload.get("enabled")
        if not isinstance(enabled_raw, bool):
            raise HTTPException(status_code=400, detail="'enabled' must be boolean.")

        try:
            updated = trading_service.set_mt5_live_order_symbol_enabled(symbol, enabled_raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "updated": updated,
            "items": trading_service.get_mt5_live_order_toggle_states(),
        }

    @app.get("/api/mt5/profiles")
    async def list_mt5_profiles(
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        items = mt5_profile_service.list_profiles(db, principal.scope)
        return {
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": next((item for item in items if item.get("is_active")), None),
            "items": items,
        }

    @app.post("/api/mt5/profiles")
    async def create_mt5_profile(
        request: Request,
        payload: Mt5ProfileCreateRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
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
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "item": profile,
            "items": mt5_profile_service.list_profiles(db, principal.scope),
            "encryption_ready": mt5_profile_service.encryption_ready,
            "active_profile": active_profile,
            "worker_status": "PENDING" if active_profile else None,
        }

    @app.post("/api/mt5/profiles/test")
    async def test_mt5_profile(
        payload: Mt5ProfileCreateRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        _reject_caller_ownership(payload)
        return await mt5_profile_service.test_connection(payload)

    @app.post("/api/mt5/profiles/preview")
    async def preview_mt5_profile_snapshot(
        payload: Mt5ProfileCreateRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            preview_settings = mt5_profile_service.build_preview_settings_from_payload(payload)
            snapshot = await trading_service.build_snapshot_with_runtime_settings(
                db,
                preview_settings,
                market_data_symbol=preview_settings.mt5_symbol,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "preview_profile": {
                "label": payload.label,
                "server": payload.server,
                "primary_symbol": preview_settings.mt5_symbol,
                "symbols": preview_settings.effective_mt5_symbols,
            },
            "snapshot": serialize_snapshot(snapshot),
        }

    @app.post("/api/mt5/profiles/{profile_id}/test")
    async def test_saved_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            return await mt5_profile_service.test_saved_profile(db, profile_id, principal.scope)
        except ValueError as exc:
            raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail="MT5 profile not found." if "not found" in str(exc).lower() else str(exc)) from exc

    @app.post("/api/mt5/profiles/{profile_id}/preview")
    async def preview_saved_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        try:
            _reject_caller_ownership(payload)
            preview_settings, profile = mt5_profile_service.build_preview_settings_from_profile(db, profile_id, principal.scope)
            snapshot = await trading_service.build_snapshot_with_runtime_settings(
                db,
                preview_settings,
                market_data_symbol=preview_settings.mt5_symbol,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "profile": profile,
            "snapshot": serialize_snapshot(snapshot),
        }

    @app.post("/api/mt5/profiles/{profile_id}/activate")
    async def activate_mt5_profile(
        request: Request,
        profile_id: int,
        payload: Mt5ProfileActivateRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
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

    @app.delete("/api/mt5/profiles/{profile_id}")
    async def delete_mt5_profile(
        profile_id: int,
        payload: OwnerScopedRequest,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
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

    @app.get("/api/mobile/bootstrap")
    async def mobile_bootstrap(
        request: Request,
        session_context: dict[str, Any] = Depends(require_mobile_session),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, session_context["owner_id"]),
        }

    @app.get("/api/mobile/mt5/profiles")
    async def mobile_list_mt5_profiles(
        request: Request,
        session_context: dict[str, Any] = Depends(require_mobile_session),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, session_context["owner_id"]),
        }

    @app.post("/api/mobile/mt5/profiles")
    async def mobile_create_mt5_profile(
        request: Request,
        payload: Mt5ProfileCreateRequest,
        session_context: dict[str, Any] = Depends(require_mobile_session),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        owner_id = session_context["owner_id"]
        scope = _mobile_scope(session_context)
        _reject_caller_ownership(payload)
        create_payload = payload.model_copy(update={"set_active": False})
        profile = mt5_profile_service.create_profile(db, create_payload, scope)
        if payload.set_active:
            try:
                await mt5_profile_service.activate_runtime_profile(db, profile["id"], scope=scope)
                request.app.state.tenant_runtime.select_profile(db, scope, profile["id"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, owner_id),
        }

    @app.post("/api/mobile/mt5/profiles/{profile_id}/activate")
    async def mobile_activate_mt5_profile(
        request: Request,
        profile_id: int,
        payload: OwnerScopedRequest,
        session_context: dict[str, Any] = Depends(require_mobile_session),
        db: Session = Depends(get_db),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
    ) -> dict[str, Any]:
        owner_id = session_context["owner_id"]
        scope = _mobile_scope(session_context)
        _reject_caller_ownership(payload)
        try:
            await mt5_profile_service.activate_runtime_profile(db, profile_id, scope=scope)
            request.app.state.tenant_runtime.select_profile(db, scope, profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "auth": session_context,
            **_build_mobile_profile_contract(request, db, mt5_profile_service, owner_id),
        }

    @app.get("/api/mobile/mt5/snapshot")
    async def mobile_mt5_snapshot(
        request: Request,
        market_data_symbol: str | None = None,
        session_context: dict[str, Any] = Depends(require_mobile_session),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
        mt5_profile_service: Mt5ProfileService = Depends(get_mt5_profile_service),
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
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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
                "pro_analysis_gate_blocked": snapshot.pro_analysis_gate_blocked,
                "pro_analysis_gate_reasons": snapshot.pro_analysis_gate_reasons,
                "pro_analysis_vote_action": snapshot.pro_analysis_vote_action,
                "pro_analysis_final_action": snapshot.pro_analysis_final_action,
                "pro_analysis_session_name": snapshot.pro_analysis_session_name,
                "pro_analysis_session_allowed": snapshot.pro_analysis_session_allowed,
                "pro_analysis_quality_gate_passed": snapshot.pro_analysis_quality_gate_passed,
                "pro_analysis_rr": snapshot.pro_analysis_rr,
            },
        }

    @app.post("/api/mobile/auth/register")
    async def mobile_register(
        request: Request,
        payload: MobileAuthRegisterRequest,
        db: Session = Depends(get_db),
        mobile_auth_service: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        if not request.app.state.settings.saas_registration_enabled:
            raise HTTPException(status_code=403, detail="Public registration is disabled.")
        rate_key = _build_auth_rate_limit_key(request, "register", payload.email)
        retry_after = request.app.state.auth_rate_limiter.retry_after_seconds(db, rate_key)
        if retry_after is not None:
            raise HTTPException(status_code=429, detail=f"Too many register attempts. Retry in {retry_after} seconds.")
        try:
            result = mobile_auth_service.register_user(db, payload)
        except ValueError as exc:
            request.app.state.auth_rate_limiter.record_failure(db, rate_key)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        request.app.state.auth_rate_limiter.reset(db, rate_key)
        return result

    @app.post("/api/mobile/auth/login")
    async def mobile_login(
        request: Request,
        payload: MobileAuthLoginRequest,
        db: Session = Depends(get_db),
        mobile_auth_service: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        rate_key = _build_auth_rate_limit_key(request, "login", payload.email)
        retry_after = request.app.state.auth_rate_limiter.retry_after_seconds(db, rate_key)
        if retry_after is not None:
            raise HTTPException(status_code=429, detail=f"Too many login attempts. Retry in {retry_after} seconds.")
        try:
            result = mobile_auth_service.login_user(db, payload)
        except ValueError as exc:
            request.app.state.auth_rate_limiter.record_failure(db, rate_key)
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        request.app.state.auth_rate_limiter.reset(db, rate_key)
        return result

    @app.get("/api/mobile/auth/session")
    async def mobile_session_status(
        session_context: dict[str, Any] = Depends(require_mobile_session),
    ) -> dict[str, Any]:
        return session_context

    @app.post("/api/mobile/auth/logout")
    async def mobile_logout(
        token: str = Depends(_extract_session_token),
        db: Session = Depends(get_db),
        mobile_auth_service: MobileAuthService = Depends(get_mobile_auth_service),
    ) -> dict[str, Any]:
        try:
            session = mobile_auth_service.revoke_session(db, token)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return {"session": session, "revoked": True}

    @app.get("/api/reconciliation/status")
    async def get_reconciliation_status(request: Request, _: None = Depends(enforce_operator_access)) -> dict[str, Any]:
        return {
            "last_run": request.app.state.bot_state.get("reconciliation_last_run"),
            "last_error": request.app.state.bot_state.get("reconciliation_last_error"),
            "last_result": request.app.state.bot_state.get("reconciliation_last_result"),
        }

    @app.get("/api/journal/executions")
    async def get_execution_journal(
        limit: int = 100,
        symbol: str | None = None,
        reconciliation_status: str | None = None,
        since: str | None = None,
        _: None = Depends(enforce_operator_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        parsed_since: datetime | None = None
        if since:
            try:
                normalized = since.replace("Z", "+00:00")
                parsed_since = datetime.fromisoformat(normalized)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid 'since' timestamp. Use ISO-8601 format.") from exc

        trades = trading_service.list_execution_journal(
            db,
            limit=limit,
            symbol=symbol,
            reconciliation_status=reconciliation_status,
            since=parsed_since,
        )
        return {
            "filters": {
                "limit": max(1, min(limit, 500)),
                "symbol": symbol,
                "reconciliation_status": reconciliation_status.upper() if reconciliation_status else None,
                "since": parsed_since.isoformat() if parsed_since else None,
            },
            "count": len(trades),
            "items": [
                {
                    "id": trade.id,
                    "symbol": trade.symbol,
                    "signal_symbol": trade.signal_symbol or trade.symbol,
                    "execution_symbol": trade.execution_symbol or trade.symbol,
                    "side": trade.side,
                    "quantity": trade.quantity,
                    "price": trade.price,
                    "intended_price": trade.intended_price,
                    "fill_price": trade.fill_price,
                    "slippage_pct": trade.slippage_pct,
                    "fee_amount": trade.fee_amount,
                    "quote_amount": trade.quote_amount,
                    "entry_stop_loss": trade.entry_stop_loss,
                    "entry_take_profit": trade.entry_take_profit,
                    "strategy_weights": trade.strategy_weights,
                    "confidence": trade.confidence,
                    "equity_before": trade.equity_before,
                    "equity_after": trade.equity_after,
                    "realized_pnl": trade.realized_pnl,
                    "realized_pnl_pct": trade.realized_pnl_pct,
                    "outcome": trade.outcome,
                    "broker_position_id": trade.broker_position_id,
                    "reconciliation_status": trade.reconciliation_status,
                    "status": trade.status,
                    "is_dry_run": trade.is_dry_run,
                    "created_at": trade.created_at.isoformat(),
                }
                for trade in trades
            ],
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    async def metrics(request: Request, _: None = Depends(enforce_operator_access)) -> PlainTextResponse:
        observability: ObservabilityStore = request.app.state.observability
        return PlainTextResponse(content=observability.render_prometheus(), media_type="text/plain; version=0.0.4")

    @app.get("/api/ml/status")
    async def ml_status(
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        return trading_service.ml_service.status()

    @app.post("/api/ml/train")
    async def ml_train(
        request: MLTrainRequest,
        _: None = Depends(enforce_write_access),
        db: Session = Depends(get_db),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        trades = trading_service.list_execution_journal(
            db,
            limit=max(100, int(trading_service.settings.ml_training_trade_limit)),
        )
        try:
            return trading_service.ml_service.train_from_trades(
                trades=trades,
                min_samples=max(5, int(request.min_samples)),
                epochs=max(50, int(request.epochs)),
                learning_rate=max(1e-6, float(request.learning_rate)),
                validation_size=float(request.validation_size),
                random_state=int(request.random_state),
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/ml/predict")
    async def ml_predict(
        request: MLPredictRequest,
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        features = request.model_dump()
        probability_up = trading_service.ml_service.predict_up_probability(features)
        action = trading_service.ml_service.action_from_probability(
            probability_up,
            buy_threshold=float(trading_service.settings.ml_buy_probability_threshold),
            sell_threshold=float(trading_service.settings.ml_sell_probability_threshold),
        )
        return {
            "probability_up": probability_up,
            "action": action,
            "model_ready": probability_up is not None,
            "features": features,
        }

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
