from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import threading
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from time import monotonic
from types import SimpleNamespace
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.auth import build_auth_router
from app.api.administration import build_administration_router
from app.api.billing import build_billing_router
from app.api.members import build_members_router
from app.api.keys import build_keys_router
from app.services.entitlements import PlanRequired, QuotaExceeded, SubscriptionInactive
from app.services.plans import FEATURE_LABELS, PLAN_NAMES, public_plan_payload
from app.api.dependencies import (
    _build_auth_rate_limit_key,
    _build_mobile_profile_contract,
    _csrf_token,
    _extract_session_token,
    _mobile_scope,
    _reject_caller_ownership,
    _web_session_response,
    enforce_operator_access,
    enforce_write_access,
    get_mobile_auth_service,
    get_mt5_profile_service,
    get_trading_service,
    require_csrf,
    require_current_principal,
    require_legacy_dashboard_access,
    require_mobile_session,
    require_platform_access,
    require_platform_write,
    require_tenant_or_platform,
)
from app.api.dashboard import build_dashboard_router
from app.api.execution import build_execution_router
from app.api.market_intelligence import build_market_intelligence_router
from app.api.operations import build_operations_router
from app.api.positions import build_positions_router
from app.api.research import build_research_router
from app.api.risk import build_risk_router
from app.api.strategies import build_strategies_router
from app.config import Settings, get_settings
from app.database import SessionLocal, ensure_database_schema, get_db
from app.models import TenantAuditEvent, TenantPrivacyRequest
from app.schemas import EmergencyStopUpdateRequest, MLPredictRequest, MLTrainRequest, MobileAuthLoginRequest, MobileAuthRegisterRequest, Mt5ProfileActivateRequest, Mt5ProfileCreateRequest, OwnerScopedRequest, ProAnalysisExecuteRequest, ProAnalysisRequest, ResearchIngestRequest, StrategyLifecycleTransitionRequest, StrategyScorecardCreateRequest
from app.services.auth import MobileAuthService
from app.services import billing as billing_service
from app.services.dashboard import DashboardService
from app.services.observability import ObservabilityStore
from app.services.operations import OperationsService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.rate_limit import AuthRateLimiter
from app.services.research_validation import ResearchValidationService
from app.services.risk_controls import EmergencyStopService
from app.services.rls import assert_rls_ready
from app.services.telegram import TelegramNotifier
from app.services.tenancy import CurrentPrincipal, PlatformScope, TenantScope, record_tenant_audit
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


# --- No-store for dynamic responses (UI-1) ---
# A tenant page is never served from a browser cache. Static assets are
# versioned files and keep their own caching. /health stays cacheable for
# load balancers and platform probes.
class NoStoreMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        dynamic = not path.startswith("/static/") and path != "/health"
        if not dynamic:
            await self.app(scope, receive, send)
            return

        async def sender(message: Any) -> None:
            if message.get("type") == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, sender)


def _configure_http_middleware(app: FastAPI, settings: Settings) -> None:
    # Added first so it wraps everything else. Static files set their own
    # caching in the handler below via the mounted StaticFiles app; the
    # middleware still forces no-store on HTML/API responses only.
    app.add_middleware(NoStoreMiddleware)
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
    
    # Verify RLS is ready in production
    db = SessionLocal()
    try:
        assert_rls_ready(db, settings)
    finally:
        db.close()
    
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
    app.state.billing_task = None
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

    # The trial and dunning job runs on a schedule. It does not wait for an
    # operator, and it is cleared on shutdown like the other loops. It only
    # starts when billing is enabled.
    if billing_maintenance_enabled(settings):
        app.state.billing_task = asyncio.create_task(_background_billing_maintenance_loop(app))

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
        billing_task = app.state.billing_task
        if billing_task:
            billing_task.cancel()
            with suppress(asyncio.CancelledError):
                await billing_task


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


# One pass at a time inside this process. Across processes on PostgreSQL,
# the advisory lock in run_billing_maintenance_once does the same job.
_billing_maintenance_run_lock = threading.Lock()

_BILLING_MAINTENANCE_LOCK_KEY = 912_607_311


def billing_maintenance_enabled(settings: Settings) -> bool:
    """The scheduled billing loop runs only when billing is enabled."""
    return bool(getattr(settings, "billing_enabled", False))


def _skipped_billing_result() -> dict[str, int]:
    return {"trials_ended": 0, "dunning_read_only": 0, "periods_closed": 0, "skipped": 1}


async def _background_billing_maintenance_loop(app: FastAPI) -> None:
    """Run trial and dunning maintenance on a schedule in the web process."""
    settings: Settings = app.state.settings
    while billing_maintenance_enabled(settings):
        try:
            result = await run_billing_maintenance_once(settings, SessionLocal)
            if result.get("skipped"):
                _log_event("billing_maintenance_skipped", **result)
            else:
                _log_event("billing_maintenance_ok", **result)
        except Exception as exc:  # pragma: no cover - safety net for the loop
            _log_event("billing_maintenance_failed", error=str(exc))
        await asyncio.sleep(max(60, settings.billing_maintenance_interval_seconds))


async def run_billing_maintenance_once(settings: Settings, session_factory: Any) -> dict[str, int]:
    """Run one maintenance pass and return its counts.

    Separated from the loop so a test can prove that the scheduled pass ends
    a finished trial. The manual endpoint shares the same counts shape.

    A pass is skipped when billing is disabled, and when another pass is
    already running. Inside one process a plain lock stops the overlap. On
    PostgreSQL an advisory lock on a held connection stops a second web
    process from running the same pass at the same time.
    """
    if not billing_maintenance_enabled(settings):
        return _skipped_billing_result()
    if not _billing_maintenance_run_lock.acquire(blocking=False):
        return _skipped_billing_result()
    db = session_factory()
    lock_connection = None
    try:
        bind = db.get_bind()
        if bind.dialect.name == "postgresql":
            lock_connection = bind.connect()
            acquired = lock_connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": _BILLING_MAINTENANCE_LOCK_KEY},
            ).scalar()
            if not acquired:
                return _skipped_billing_result()
        result = dict(billing_service.run_maintenance(db, settings))
        result["skipped"] = 0
        return result
    finally:
        if lock_connection is not None:
            try:
                lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": _BILLING_MAINTENANCE_LOCK_KEY},
                )
            finally:
                lock_connection.close()
        db.close()
        _billing_maintenance_run_lock.release()


def get_trading_service(request: Request) -> TradingService:
    return request.app.state.trading_service


def get_mt5_profile_service(request: Request) -> Mt5ProfileService:
    return request.app.state.mt5_profile_service


def get_mobile_auth_service(request: Request) -> MobileAuthService:
    return request.app.state.mobile_auth_service


def _configure_plan_error_handlers(app: FastAPI) -> None:
    """Plan and quota refusals carry a stable code the browser can act on."""

    @app.exception_handler(PlanRequired)
    async def _plan_required(_: Request, exc: PlanRequired) -> JSONResponse:
        return JSONResponse(
            status_code=402,
            content={
                "detail": str(exc),
                "code": "PLAN_REQUIRED",
                "feature": exc.feature,
                "feature_label": FEATURE_LABELS.get(exc.feature, exc.feature),
                "required_plans": exc.required_plans,
                "required_plan_names": [PLAN_NAMES.get(code, code) for code in exc.required_plans],
                "message": "This feature is not in your plan.",
            },
        )

    @app.exception_handler(QuotaExceeded)
    async def _quota_exceeded(_: Request, exc: QuotaExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content={
                "detail": str(exc),
                "code": "QUOTA_EXCEEDED",
                "metric": exc.metric,
                "metric_label": FEATURE_LABELS.get(exc.metric, exc.metric.replace("_", " ").capitalize()),
                "limit": exc.limit,
                "used": exc.used,
                "resets_at": exc.resets_at.isoformat(),
                "message": "This plan's limit for the current period is reached.",
            },
        )

    @app.exception_handler(SubscriptionInactive)
    async def _subscription_inactive(_: Request, exc: SubscriptionInactive) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={
                "detail": str(exc),
                "code": "SUBSCRIPTION_INACTIVE",
                "status": exc.status,
                "message": "Your subscription needs attention. Read access stays open.",
            },
        )


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    _configure_plan_error_handlers(app)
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
    app.include_router(
        build_execution_router(
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_risk_router(
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_strategies_router(
            write_dependency=enforce_write_access,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_market_intelligence_router(
            write_dependency=enforce_write_access,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_administration_router(
            write_dependency=enforce_write_access,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
            profile_dependency=get_mt5_profile_service,
        )
    )
    app.include_router(
        build_billing_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_members_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_keys_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_auth_router(
            write_dependency=enforce_write_access,
            database_dependency=get_db,
        )
    )
    _configure_http_middleware(app, settings)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home_page(request: Request) -> HTMLResponse:
        """Public home page for a signed-out visitor. A signed-in user goes to the Command Center."""
        cookie = request.cookies.get(request.app.state.settings.saas_cookie_name, "")
        header_token = request.headers.get("authorization", "")
        session_token = request.headers.get("x-session-token", "")
        signed_in = bool(cookie.strip() or session_token.strip() or header_token.lower().startswith("bearer "))
        if signed_in:
            return RedirectResponse(url="/ui/command-center", status_code=307)
        return templates.TemplateResponse(request=request, name="home.html", context={"request": request, "settings": request.app.state.settings, "plans": public_plan_payload()})

    @app.get("/status", include_in_schema=False)
    async def status_page(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
        """Public status from a live database check.

        No tenant data, no secrets, no counts per tenant. The check runs
        ``SELECT 1`` on the request session. If the database fails, the
        answer is 503, so a green status is a real signal.
        """
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            _log_event("status_database_check_failed", path="/status")
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "service": request.app.state.settings.app_name, "database": "unavailable"},
            )
        checked_at = datetime.now(UTC).isoformat()
        return {"status": "operational", "service": request.app.state.settings.app_name, "database": "ok", "checked_at": checked_at}

    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def privacy_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="legal.html", context={"request": request, "settings": request.app.state.settings, "title": "Privacy", "body": "Beacon keeps each workspace separate. Your MT5 profiles, trades and records are never shared with another workspace. You can export your data or ask for deletion from your account page. Beacon stores broker passwords only in encrypted form, and only on the execution host."})

    @app.get("/terms", response_class=HTMLResponse, include_in_schema=False)
    async def terms_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="legal.html", context={"request": request, "settings": request.app.state.settings, "title": "Terms", "body": "Beacon is a private workspace for your own trading records and controls. You are responsible for your broker account, your settings and your live trading decisions. Paper mode is the default. Live execution stays off until you turn it on."})

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "settings": request.app.state.settings})

    @app.get("/pricing", response_class=HTMLResponse, include_in_schema=False)
    async def pricing_page(request: Request) -> HTMLResponse:
        """Public plan comparison. Catalog values only, never tenant state."""
        return templates.TemplateResponse(
            request=request,
            name="pricing.html",
            context={
                "request": request,
                "settings": request.app.state.settings,
                "plans": public_plan_payload(),
                "feature_labels": FEATURE_LABELS,
            },
        )

    @app.get("/invite/{token}", response_class=HTMLResponse, include_in_schema=False)
    async def invite_page(token: str, request: Request) -> HTMLResponse:
        """Accept page for a team invite. The token stays in the URL path."""
        return templates.TemplateResponse(
            request=request,
            name="invite.html",
            context={
                "request": request,
                "settings": request.app.state.settings,
                "token": token,
            },
        )

    @app.get("/legacy-dashboard", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard(
        request: Request,
        access_principal: CurrentPrincipal | None = Depends(require_legacy_dashboard_access),
        db: Session = Depends(get_db),
    ) -> HTMLResponse:
        settings: Settings = request.app.state.settings
        sunset_header = "Sat, 01 Jan 2027 00:00:00 GMT"

        # In production (legacy_control_api_enabled=false), redirect to main dashboard or return 410
        if not settings.legacy_control_api_enabled:
            if isinstance(access_principal, CurrentPrincipal):
                # Redirect tenant users to main dashboard
                from fastapi.responses import RedirectResponse
                return RedirectResponse(url="/ui/command-center", status_code=307, headers={"Sunset": sunset_header})
            # No session - return 410 Gone with deprecation message
            from fastapi.responses import HTMLResponse
            return HTMLResponse(
                content="<html><body><h1>Legacy Dashboard Deprecated</h1><p>This endpoint has been removed in production. Please use the main dashboard at <a href='/'>/</a>.</p></body></html>",
                status_code=410,
                headers={"Sunset": sunset_header}
            )

        # Development mode with legacy access: the compatibility page only needs
        # the shared tenant-scoped projection plus a principal for the top bar.
        if isinstance(access_principal, CurrentPrincipal):
            tenant_id = access_principal.tenant_id
            template_principal: Any = access_principal
            logging.warning("Legacy dashboard accessed by tenant %s - deprecated, use the main dashboard.", tenant_id)
        else:
            tenant_id = "local"
            template_principal = SimpleNamespace(display_name="Legacy operator", role="LEGACY")

        ui_context = DashboardService.ui_context(db, request.app.state, tenant_id)
        response = templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context={
                **ui_context,
                "settings": settings,
                "bot_state": request.app.state.bot_state,
                "active_page": "legacy-dashboard",
                "current_principal": template_principal,
            },
        )
        response.headers["Sunset"] = sunset_header
        response.headers["Deprecation"] = "true"
        return response

    @app.get("/api/status")
    async def get_status(
        request: Request,
        platform_scope: PlatformScope = Depends(require_platform_access),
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

    @app.get("/api/risk/emergency-stop")
    async def get_emergency_stop(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        return {"state": service.get_state(db, principal.scope), "events": service.list_events(db, principal.scope, limit=limit)}

    @app.post("/api/risk/emergency-stop")
    async def set_emergency_stop(
        payload: EmergencyStopUpdateRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(require_csrf),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        actor = f"tenant-operator@{principal.user_public_id}"
        try:
            state = service.set_state(db, principal.scope, enabled=payload.enabled, reason=payload.reason, changed_by=actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state, "message": "Emergency entry halt updated; position-reducing exits remain allowed."}

    @app.get("/api/reconciliation/status")
    async def get_reconciliation_status(request: Request, principal: CurrentPrincipal = Depends(require_current_principal)) -> dict[str, Any]:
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
        scope: TenantScope | PlatformScope = Depends(require_tenant_or_platform),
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
            tenant_id=None if isinstance(scope, PlatformScope) else scope.tenant_id,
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
    async def metrics(request: Request, platform_scope: PlatformScope = Depends(require_platform_access)) -> PlainTextResponse:
        observability: ObservabilityStore = request.app.state.observability
        return PlainTextResponse(content=observability.render_prometheus(), media_type="text/plain; version=0.0.4")

    @app.get("/api/ml/status")
    async def ml_status(
        principal: CurrentPrincipal = Depends(require_current_principal),
        trading_service: TradingService = Depends(get_trading_service),
    ) -> dict[str, Any]:
        return trading_service.ml_service.status()

    @app.post("/api/ml/train")
    async def ml_train(
        request: MLTrainRequest,
        platform_scope: PlatformScope = Depends(require_platform_write),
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
        principal: CurrentPrincipal = Depends(require_current_principal),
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
