"""Public and legacy pages and API routes formerly inline in ``app/main.py``."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.dependencies import (
    require_current_principal,
    require_legacy_dashboard_access,
    require_platform_access,
    require_platform_write,
    require_scoped_write,
    require_tenant_or_platform,
)
from app.config import Settings

from app.schemas import EmergencyStopUpdateRequest, MLPredictRequest, MLTrainRequest
from app.services.bot_runtime import (
    build_deferred_mt5_startup_state,
    build_mt5_position_fallback,
    build_snapshot_error_message,
    has_deferred_mt5_startup,
    load_mt5_live_order_toggle_states,
    load_mt5_position_status,
    load_mt5_symbol_readiness,
)
from app.services.dashboard import DashboardService
from app.services.static_assets import static_url
from app.services.observability import ObservabilityStore
from app.services.plans import FEATURE_LABELS, public_plan_payload, tenant_plan_payload
from app.services.risk_controls import EmergencyStopService
from app.services.tenancy import CurrentPrincipal, PlatformScope, TenantScope
from app.services.trading import TradingService

templates = Jinja2Templates(directory="app/templates")
from app.domain.strategy.engine import strategy_display_name as _strategy_display_name
templates.env.filters["strategy_display_name"] = _strategy_display_name
templates.env.globals["static_url"] = static_url
logger = logging.getLogger("beacon.bot")


def _log_event(event: str, **fields: Any) -> None:
    payload = {"event": event, **fields}
    logger.info(json.dumps(payload, default=str))


def build_pages_router(
    *,
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["pages"])

    @router.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home_page(request: Request, db: Session = Depends(database_dependency)) -> HTMLResponse:
        """Public home page for a signed-out visitor. A signed-in user goes to the Command Center.

        A cookie alone is not proof of a session. An expired or revoked token used
        to send the visitor to a private page, which answered "Invalid or expired
        session". The token is checked here, and a bad one is cleared.
        """
        settings: Settings = request.app.state.settings
        token = (request.cookies.get(settings.saas_cookie_name, "") or "").strip()
        if not token:
            token = (request.headers.get("x-session-token", "") or "").strip()
        if not token:
            authorization = request.headers.get("authorization", "")
            if authorization.lower().startswith("bearer "):
                token = authorization[7:].strip()

        signed_in = False
        if token:
            auth_service = getattr(request.app.state, "mobile_auth_service", None)
            if auth_service is not None:
                try:
                    context = auth_service.get_session_context(db, token)
                except Exception:
                    signed_in = False
                else:
                    signed_in = isinstance(context.get("principal"), CurrentPrincipal)

        if signed_in:
            return RedirectResponse(url="/ui/command-center", status_code=307)

        response = templates.TemplateResponse(
            request=request,
            name="marketing/home.html",
            context={"request": request, "settings": settings, "plans": public_plan_payload()},
        )
        if token:
            response.delete_cookie(settings.saas_cookie_name, path="/")
        return response

    @router.get("/status", include_in_schema=False)
    async def status_page(request: Request, db: Session = Depends(database_dependency)) -> dict[str, Any]:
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

    @router.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def privacy_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="legal.html", context={"request": request, "settings": request.app.state.settings, "title": "Privacy", "body": "Beacon keeps each workspace separate. Your MT5 profiles, trades and records are never shared with another workspace. You can export your data or ask for deletion from your account page. Beacon stores broker passwords only in encrypted form, and only on the execution host. The paper leaderboard is opt-in. It shows only a pseudonym and paper scorecard metrics. It never shows your email or live results. You can withdraw at any time."})

    @router.get("/terms", response_class=HTMLResponse, include_in_schema=False)
    async def terms_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="legal.html", context={"request": request, "settings": request.app.state.settings, "title": "Terms", "body": "Beacon is a private workspace for your own trading records and controls. You are responsible for your broker account, your settings and your live trading decisions. Paper mode is the default. Live execution stays off until you turn it on."})

    @router.get("/share/track-record/{token}", response_class=HTMLResponse, include_in_schema=False)
    async def shared_track_record(token: str, request: Request, db: Session = Depends(database_dependency)) -> HTMLResponse:
        from app.services.paper_share import PaperShareService

        summary = PaperShareService().public_track_record(db, token)
        if summary is None:
            raise HTTPException(status_code=404, detail="Share link not found or revoked.")
        return templates.TemplateResponse(
            request=request,
            name="pages/track_record_share.html",
            context={"request": request, "settings": request.app.state.settings, "summary": summary},
        )

    @router.get("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "settings": request.app.state.settings})

    @router.get("/register", response_class=HTMLResponse, include_in_schema=False)
    async def register_page(request: Request) -> HTMLResponse:
        plan = (request.query_params.get("plan") or "").strip().upper()
        if plan not in ("PAPER", "TRADER", "DESK"):
            plan = ""
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={"request": request, "settings": request.app.state.settings, "selected_plan": plan},
        )

    @router.get("/pricing", response_class=HTMLResponse, include_in_schema=False)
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

    @router.get("/invite/{token}", response_class=HTMLResponse, include_in_schema=False)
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

    @router.get("/legacy-dashboard", response_class=HTMLResponse, include_in_schema=False)
    async def dashboard(
        request: Request,
        access_principal: CurrentPrincipal | None = Depends(require_legacy_dashboard_access),
        db: Session = Depends(database_dependency),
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
        ui_context.setdefault("plan", tenant_plan_payload(db, tenant_id) if isinstance(access_principal, CurrentPrincipal) else None)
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

    @router.get("/api/status")
    async def get_status(
        request: Request,
        platform_scope: PlatformScope = Depends(require_platform_access),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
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
                "strategy_session_allowed": snapshot.strategy_session_allowed,
                "news_stand_aside": snapshot.news_stand_aside,
                "news_stand_aside_reason": snapshot.news_stand_aside_reason,
                "macro_bias": snapshot.macro_bias,
                "macro_bias_allowed": snapshot.macro_bias_allowed,
                "macro_bias_available": snapshot.macro_bias_available,
                "macro_bias_source": snapshot.macro_bias_source,
                "macro_as_of": snapshot.macro_as_of,
                "macro_stale": snapshot.macro_stale,
                "macro_proxy": snapshot.macro_proxy,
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

    @router.get("/api/risk/emergency-stop")
    async def get_emergency_stop(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        principal: CurrentPrincipal = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        return {"state": service.get_state(db, principal.scope), "events": service.list_events(db, principal.scope, limit=limit)}

    @router.post("/api/risk/emergency-stop")
    async def set_emergency_stop(
        payload: EmergencyStopUpdateRequest,
        request: Request,
        principal: CurrentPrincipal = Depends(require_scoped_write("risk.write", role_required=False)),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        service: EmergencyStopService = request.app.state.emergency_stop
        actor = f"tenant-operator@{principal.user_public_id}"
        try:
            state = service.set_state(db, principal.scope, enabled=payload.enabled, reason=payload.reason, changed_by=actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"state": state, "message": "Emergency entry halt updated; position-reducing exits remain allowed."}

    @router.get("/api/reconciliation/status")
    async def get_reconciliation_status(request: Request, principal: CurrentPrincipal = Depends(require_current_principal)) -> dict[str, Any]:
        return {
            "last_run": request.app.state.bot_state.get("reconciliation_last_run"),
            "last_error": request.app.state.bot_state.get("reconciliation_last_error"),
            "last_result": request.app.state.bot_state.get("reconciliation_last_result"),
        }

    @router.get("/api/journal/executions")
    async def get_execution_journal(
        limit: int = 100,
        symbol: str | None = None,
        reconciliation_status: str | None = None,
        since: str | None = None,
        scope: TenantScope | PlatformScope = Depends(require_tenant_or_platform),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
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

    @router.get("/api/journal/signals")
    async def get_signal_journal(
        limit: int = 100,
        symbol: str | None = None,
        since: str | None = None,
        until: str | None = None,
        scope: TenantScope | PlatformScope = Depends(require_tenant_or_platform),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        parsed_since: datetime | None = None
        parsed_until: datetime | None = None
        if since:
            try:
                parsed_since = datetime.fromisoformat(since.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid 'since' timestamp. Use ISO-8601 format.") from exc
        if until:
            try:
                parsed_until = datetime.fromisoformat(until.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid 'until' timestamp. Use ISO-8601 format.") from exc

        items = trading_service.list_signal_journals(
            db,
            limit=limit,
            symbol=symbol,
            since=parsed_since,
            until=parsed_until,
            tenant_id=None if isinstance(scope, PlatformScope) else scope.tenant_id,
        )
        return {
            "filters": {
                "limit": max(1, min(limit, 500)),
                "symbol": symbol,
                "since": parsed_since.isoformat() if parsed_since else None,
                "until": parsed_until.isoformat() if parsed_until else None,
            },
            "count": len(items),
            "items": [
                {
                    "id": item.id,
                    "symbol": item.symbol,
                    "signal": item.signal,
                    "direction": item.direction,
                    "confidence": item.confidence,
                    "candle_snapshot": item.candle_snapshot,
                    "news_context": item.news_context,
                    "strategy_config_id": item.strategy_config_id,
                    "strategy_config_version": item.strategy_config_version,
                    "model_version": item.model_version,
                    "outcome": item.outcome,
                    "trade_id": item.trade_id,
                    "created_at": item.created_at.isoformat(),
                }
                for item in items
            ],
        }

    @router.get("/metrics", response_class=PlainTextResponse)
    async def metrics(request: Request, platform_scope: PlatformScope = Depends(require_platform_access)) -> PlainTextResponse:
        observability: ObservabilityStore = request.app.state.observability
        return PlainTextResponse(content=observability.render_prometheus(), media_type="text/plain; version=0.0.4")

    @router.get("/api/ml/status")
    async def ml_status(
        principal: CurrentPrincipal = Depends(require_current_principal),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        return trading_service.ml_service.status()

    @router.post("/api/ml/train")
    async def ml_train(
        request: MLTrainRequest,
        platform_scope: PlatformScope = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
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

    @router.post("/api/ml/predict")
    async def ml_predict(
        request: MLPredictRequest,
        principal: CurrentPrincipal = Depends(require_current_principal),
        trading_service: TradingService = Depends(trading_dependency),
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

    return router
