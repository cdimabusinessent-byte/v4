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
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.auth import build_auth_router
from app.api.administration import build_administration_router
from app.api.alerts import build_alerts_router
from app.api.billing import build_billing_router
from app.api.members import build_members_router
from app.api.keys import build_keys_router
from app.api.ai_credentials import build_ai_credentials_router
from app.api.strategy_assistant import build_strategy_assistant_router
from app.api.leaderboard import build_leaderboard_router
from app.api.companion import build_companion_router
from app.api.pages import build_pages_router
from app.api.push import build_push_router
from app.api.pwa import build_pwa_router
from app.services.credits import CreditsExhausted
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
    require_write_role,
    require_legacy_dashboard_access,
    require_mobile_session,
    require_platform_access,
    require_platform_write,
    require_scoped_write,
    require_tenant_or_platform,
)
from app.api.dashboard import build_dashboard_router
from app.api.execution import build_execution_router
from app.api.market_intelligence import build_market_intelligence_router
from app.api.intelligence import build_intelligence_router
from app.api.operations import build_operations_router
from app.api.positions import build_positions_router
from app.api.research import build_research_router
from app.api.risk import build_risk_router
from app.api.strategies import build_strategies_router
from app.api.signal_dashboard import build_signal_dashboard_router
from app.api.trading_settings import build_trading_settings_router
from app.api.risk_overrides import build_risk_overrides_router
from app.api.tenant_risk_defaults import build_tenant_risk_defaults_router
from app.api.strategy_configs import build_strategy_configs_router
from app.api.paper_ledger import build_paper_ledger_router
from app.api.goals import build_goals_router
from app.api.signal_tickets import build_signal_tickets_router
from app.config import Settings, get_settings
from app.database import SessionLocal, ensure_database_schema, get_db
from app.models import TenantAuditEvent, TenantPrivacyRequest
from app.schemas import EmergencyStopUpdateRequest, MLPredictRequest, MLTrainRequest, MobileAuthLoginRequest, MobileAuthRegisterRequest, Mt5ProfileActivateRequest, Mt5ProfileCreateRequest, OwnerScopedRequest, ProAnalysisExecuteRequest, ProAnalysisRequest, ResearchIngestRequest, StrategyLifecycleTransitionRequest, StrategyScorecardCreateRequest
from app.services.auth import MobileAuthService
from app.services import billing as billing_service
from app.services.dashboard import DashboardService
from app.services.intelligence.sources import seed_sources_if_enabled
from app.services.observability import ObservabilityStore
from app.services.operations import OperationsService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.paper_ledger import PaperLedgerService
from app.services.paper_ledger import PaperLedgerService
from app.services.ai_credentials import AiCredentialService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenant_scorecards import TenantScorecardService
from app.services.rate_limit import AuthRateLimiter
from app.services.research_validation import ResearchValidationService
from app.services.risk_controls import EmergencyStopService
from app.services.rls import assert_rls_ready
from app.services.telegram import TelegramNotifier
from app.services.tenancy import CurrentPrincipal, PlatformScope, TenantScope, record_tenant_audit
from app.services.tenant_runtime import TenantRuntimeService
from app.services.trading import TradingService
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle
from app.services.bot_runtime import (
    _BILLING_MAINTENANCE_LOCK_KEY,
    NoStoreMiddleware,
    _background_billing_maintenance_loop,
    _background_intelligence_refresh_loop,
    _background_macro_refresh_loop,
    _background_reconciliation_loop,
    _background_trading_loop,
    _background_tenant_schedule_loop,
    _billing_maintenance_run_lock,
    _configure_http_middleware,
    _log_event,
    _skipped_billing_result,
    billing_maintenance_enabled,
    macro_refresh_enabled,
    intelligence_refresh_enabled,
    intelligence_retention_enabled,
    run_intelligence_refresh_once,
    build_bot_state,
    build_deferred_mt5_startup_state,
    build_mt5_position_fallback,
    build_runtime_activation_snapshot,
    build_snapshot_error_message,
    has_deferred_mt5_startup,
    load_mt5_live_order_toggle_states,
    load_mt5_position_status,
    load_mt5_symbol_readiness,
    mark_mt5_runtime_ready,
    parse_symbol_list,
    run_billing_maintenance_once,
    serialize_snapshot,
    should_defer_mt5_startup_checks,
)

logger = logging.getLogger("beacon.bot")



@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    from app.services.trading_settings import apply_saved

    apply_saved(settings)
    settings.validate_saas_configuration()
    ensure_database_schema()
    
    # Verify RLS is ready in production
    db = SessionLocal()
    try:
        assert_rls_ready(db, settings)
    finally:
        db.close()

    # An enabled intelligence engine needs the official source rows. The seed
    # is idempotent and never overwrites an operator's edits.
    if settings.intelligence_enabled:
        db = SessionLocal()
        try:
            seed_sources_if_enabled(db, settings)
        except Exception as exc:  # startup must not depend on public data
            _log_event("intelligence_source_seed_failed", error=str(exc))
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
    try:
        from app.services.bot_runtime import load_fvg_execution_state

        app.state.bot_state["fvg_execution_enabled"] = load_fvg_execution_state(settings)
    except Exception:
        pass
    app.state.bot_task = None
    app.state.tenant_schedule_task = None
    app.state.reconcile_task = None
    app.state.billing_task = None
    app.state.macro_task = None
    app.state.intelligence_task = None
    app.state.telegram_notifier = TelegramNotifier(settings)
    app.state.observability = ObservabilityStore()
    app.state.operations = OperationsService()
    app.state.tenant_runtime = TenantRuntimeService()
    app.state.mt5_profile_service = Mt5ProfileService(settings)
    app.state.ai_credential_service = AiCredentialService(settings)
    app.state.strategy_config_service = StrategyConfigService(settings)
    app.state.paper_ledger_service = PaperLedgerService()
    app.state.tenant_scorecard_service = TenantScorecardService(settings)
    from app.services.email import build_password_reset_deliverer, build_mfa_recovery_deliverer

    app.state.password_reset_deliver = build_password_reset_deliverer()
    app.state.mfa_recovery_deliver = build_mfa_recovery_deliverer()
    app.state.mobile_auth_service = MobileAuthService(
        settings=settings,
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

    if startup_runtime_ready:
        app.state.tenant_schedule_task = asyncio.create_task(_background_tenant_schedule_loop(app))

    if startup_runtime_ready and settings.reconciliation_enabled and settings.live_trading_enabled:
        app.state.reconcile_task = asyncio.create_task(_background_reconciliation_loop(app))

    # The maintenance job runs on a schedule. It does not wait for an
    # operator, and it is cleared on shutdown like the other loops. It runs
    # trial and dunning work when billing is enabled, and intelligence data
    # retention when the engine is enabled.
    if billing_maintenance_enabled(settings) or intelligence_retention_enabled(settings):
        app.state.billing_task = asyncio.create_task(_background_billing_maintenance_loop(app))

    # Refresh the macro bias snapshot on a schedule so the page is never stale.
    if macro_refresh_enabled(settings):
        app.state.macro_task = asyncio.create_task(_background_macro_refresh_loop(app))

    # Collect due intelligence sources on a schedule. The engine is off by
    # default, so this loop does not start unless an operator enables it.
    if intelligence_refresh_enabled(settings):
        app.state.intelligence_task = asyncio.create_task(_background_intelligence_refresh_loop(app))

    try:
        yield
    finally:
        bot_task = app.state.bot_task
        if bot_task:
            bot_task.cancel()
            with suppress(asyncio.CancelledError):
                await bot_task
        tenant_schedule_task = getattr(app.state, "tenant_schedule_task", None)
        if tenant_schedule_task:
            tenant_schedule_task.cancel()
            with suppress(asyncio.CancelledError):
                await tenant_schedule_task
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
        macro_task = getattr(app.state, "macro_task", None)
        if macro_task:
            macro_task.cancel()
            with suppress(asyncio.CancelledError):
                await macro_task
        intelligence_task = getattr(app.state, "intelligence_task", None)
        if intelligence_task:
            intelligence_task.cancel()
            with suppress(asyncio.CancelledError):
                await intelligence_task



def get_trading_service(request: Request) -> TradingService:
    return request.app.state.trading_service


def get_mt5_profile_service(request: Request) -> Mt5ProfileService:
    return request.app.state.mt5_profile_service


def get_strategy_config_service(request: Request) -> StrategyConfigService:
    return request.app.state.strategy_config_service


def get_paper_ledger_service(request: Request) -> PaperLedgerService:
    return request.app.state.paper_ledger_service


def get_tenant_scorecard_service(request: Request) -> TenantScorecardService:
    service = getattr(request.app.state, "tenant_scorecard_service", None)
    if service is None:
        service = TenantScorecardService(getattr(request.app.state, "settings", None))
        request.app.state.tenant_scorecard_service = service
    return service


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

    @app.exception_handler(CreditsExhausted)
    async def _credits_exhausted(_: Request, exc: CreditsExhausted) -> JSONResponse:
        return JSONResponse(
            status_code=402,
            content={
                "detail": str(exc),
                "code": "CREDITS_EXHAUSTED",
                "bucket": exc.bucket,
                "cost": exc.cost,
                "balance": exc.balance,
                "resets_at": exc.resets_at.isoformat(),
                "topup_min_cents": exc.topup_min_cents,
                "message": "This bucket has no credits left for the action.",
            },
        )



def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    _configure_plan_error_handlers(app)
    app.mount("/static", StaticFiles(directory="app/static"), name="static")

    @app.get("/api/fvg-sell-setup/check")
    async def fvg_sell_setup_check(
        symbol: str = "EURUSDz",
        _: CurrentPrincipal = Depends(require_current_principal),
    ):
        trading = app.state.trading_service
        result = await trading.check_fvg_sell_setup(symbol)
        return {"symbol": symbol, "setup": result}

    @app.get("/api/fvg-sell-setup/execution")
    async def fvg_sell_setup_execution_status(
        request: Request,
        _: CurrentPrincipal = Depends(require_current_principal),
    ):
        state = getattr(request.app.state, "bot_state", {})
        return {"enabled": bool(state.get("fvg_execution_enabled", False))}

    @app.post("/api/fvg-sell-setup/execution")
    async def fvg_sell_setup_execution_toggle(
        request: Request,
        _: CurrentPrincipal = Depends(require_write_role),
    ):
        payload = await request.json()
        enabled = bool(payload.get("enabled", False))
        state = getattr(request.app.state, "bot_state", None)
        if isinstance(state, dict):
            state["fvg_execution_enabled"] = enabled
        settings = getattr(request.app.state, "settings", None)
        if settings is not None:
            try:
                from app.services.bot_runtime import save_fvg_execution_state

                save_fvg_execution_state(settings, enabled)
            except Exception:
                pass
        return {"enabled": enabled}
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
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_research_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("research.write"),
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_positions_router(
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
            operator_dependency=require_current_principal,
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
        build_strategy_configs_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
            service_dependency=get_strategy_config_service,
            scorecard_service_dependency=get_tenant_scorecard_service,
            profile_service_dependency=get_mt5_profile_service,
        )
    )
    app.include_router(
        build_risk_overrides_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_tenant_risk_defaults_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_paper_ledger_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
            service_dependency=get_paper_ledger_service,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_goals_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_signal_tickets_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_market_intelligence_router(
            trading_dependency=get_trading_service,
        )
    )
    app.include_router(
        build_intelligence_router(
            session_factory=SessionLocal,
            refresh_runner=run_intelligence_refresh_once,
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
        build_alerts_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_ai_credentials_router(
            operator_dependency=require_current_principal,
            write_dependency=require_write_role,
            database_dependency=get_db,
            settings=settings,
        )
    )
    app.include_router(
        build_strategy_assistant_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
            settings=settings,
        )
    )
    app.include_router(
        build_leaderboard_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("strategies.write"),
            database_dependency=get_db,
            settings=settings,
        )
    )
    app.include_router(
        build_companion_router(
            operator_dependency=require_current_principal,
            write_dependency=require_write_role,
            database_dependency=get_db,
            settings=settings,
        )
    )
    app.include_router(
        build_auth_router(
            write_dependency=enforce_write_access,
            database_dependency=get_db,
        )
    )
    app.include_router(build_pwa_router())
    app.include_router(
        build_push_router(
            read_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
        )
    )
    app.include_router(
        build_signal_dashboard_router(
            operator_dependency=require_current_principal,
            write_dependency=require_csrf,
            database_dependency=get_db,
            trading_dependency=get_trading_service,
            profile_dependency=get_mt5_profile_service,
        )
    )
    app.include_router(
        build_trading_settings_router(
            operator_dependency=require_current_principal,
            write_dependency=require_scoped_write("settings.write"),
            database_dependency=get_db,
            trading_dependency=get_trading_service,
            profile_dependency=get_mt5_profile_service,
        )
    )
    _configure_http_middleware(app, settings)

    app.include_router(
        build_pages_router(
            database_dependency=get_db,
            trading_dependency=get_trading_service,
        )
    )


    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app



app = create_app()
