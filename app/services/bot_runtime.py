"""Bot runtime helpers, background loops, and HTTP middleware."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.trusted_host import PlatformProbeTrustedHostMiddleware
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, Settings
from app.database import SessionLocal, get_db
from app.services import billing as billing_service
from app.models import StrategyConfig, Tenant
from app.services.observability import ObservabilityStore
from app.services.strategy_runtime import set_database_tenant
from app.services.tenancy import TenantScope
from app.services.telegram import TelegramNotifier
from app.services.trading import TradingService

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
        "last_paper_results": [],
        "last_paper_run": None,
        "last_paper_error": None,
        "last_fvg_sell_setup_results": [],
        "fvg_execution_enabled": False,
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


def fvg_execution_state_path(settings: Any) -> Path:
    """File that keeps the FVG execution toggle across restarts."""
    configured = str(getattr(settings, "fvg_execution_state_path", "") or "").strip()
    if configured:
        return Path(configured)
    # Keep runtime state out of the project root so it does not pollute the
    # repository and is not confused with checked-in files.
    return PROJECT_ROOT / "data" / "fvg_execution.json"


def load_fvg_execution_state(settings: Any, path: Path | None = None) -> bool:
    """Read the persisted toggle. Missing or bad files mean off."""
    target = path or fvg_execution_state_path(settings)
    if not target.exists():
        return False
    try:
        stored = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(stored, dict):
        return False
    return bool(stored.get("enabled", False))


def save_fvg_execution_state(settings: Any, enabled: bool, path: Path | None = None) -> None:
    """Write the toggle so it survives a restart."""
    target = path or fvg_execution_state_path(settings)
    temporary = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps({"enabled": bool(enabled)}, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(target)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise




# --- Cache policy for responses (UI-1 + PWA) ---
# A tenant page is never served from a browser cache. Static assets carry
# stable URLs, so they must revalidate (no-cache): an immutable cache can
# keep an old CSS or JS file after a deploy. The public PWA assets
# (manifest, service worker, offline page) set their own publishable cache
# policy in their routes and keep it. /health stays cacheable for load
# balancers and platform probes.
_PWA_PUBLIC_PATHS = {"/manifest.webmanifest", "/sw.js", "/offline"}


class NoStoreMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in _PWA_PUBLIC_PATHS or path == "/health":
            # Keep the route's own Cache-Control header untouched.
            await self.app(scope, receive, send)
            return
        if path.startswith("/static/"):
            cache_value = b"no-cache"
        else:
            cache_value = b"no-store"

        async def sender(message: Any) -> None:
            if message.get("type") == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                headers.append((b"cache-control", cache_value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, sender)


def _configure_http_middleware(app: FastAPI, settings: Settings) -> None:
    # Added first so it wraps everything else. Static files and the public
    # PWA assets keep their own cache policy; the middleware still forces
    # no-store on HTML/API responses only.
    app.add_middleware(NoStoreMiddleware)
    
    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        path = request.url.path
        if path == "/ui/companion" and bool(getattr(settings, "ai_companion_voice_enabled", False)):
            policy = "camera=(), microphone=(self), geolocation=()"
        else:
            policy = "camera=(), microphone=(), geolocation=()"
        response.headers.setdefault("Permissions-Policy", policy)
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        return response
    if settings.https_redirect_enabled:
        app.add_middleware(HTTPSRedirectMiddleware)

    if settings.effective_trusted_hosts:
        app.add_middleware(PlatformProbeTrustedHostMiddleware, allowed_hosts=settings.effective_trusted_hosts)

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


def active_paper_tenant_ids(db: Session) -> list[str]:
    """Tenant ids that own the one active user paper config.

    A tenant id is a user account id in this app. A tenant with an active
    paper config gets a paper cycle each loop pass. The paper cycle itself
    makes no trade when the tenant has no paper account yet.
    """
    rows = db.execute(
        select(StrategyConfig.tenant_id)
        .join(Tenant, Tenant.id == StrategyConfig.tenant_id)
        .where(
            StrategyConfig.track == StrategyConfig.TRACK_USER_PAPER,
            StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
            Tenant.status == "ACTIVE",
        )
        .distinct()
    ).scalars().all()
    return [str(row) for row in rows if row]


async def run_fvg_sell_setup_for_tenants(db: Session, app: Any) -> list[dict[str, Any]]:
    """Check all pairs for the FVG sell setup and alert (and optionally trade)."""
    results: list[dict[str, Any]] = []
    trading_service = getattr(app.state, "trading_service", None)
    operations = getattr(app.state, "operations", None)
    notifier = getattr(app.state, "telegram_notifier", None)
    settings = getattr(app.state, "settings", None)
    try:
        tenant_ids = active_paper_tenant_ids(db)
    except Exception:
        tenant_ids = []
    if not tenant_ids:
        tenant_ids = ["local"]
    try:
        from app.services.tenancy import TenantScope
        from app.services.tenant_runtime import TenantRuntimeService
        for tenant_id in tenant_ids:
            set_database_tenant(db, tenant_id)
            # Each tenant turns this condition on in Administration.
            if not TenantRuntimeService.fvg_sell_setup_enabled_for_tenant(db, tenant_id):
                continue
            scope = TenantScope(tenant_id=tenant_id)
            matches = await trading_service.run_fvg_sell_setup_cycle()
            for m in matches:
                if not m.get("setup"):
                    continue
                symbol = m["symbol"]
                message = f"FVG sell setup detected on {symbol}."
                if operations is not None and notifier is not None:
                    try:
                        await operations.route_alert(db, scope, event_id=None, message=message, notifier=notifier)
                    except Exception:
                        pass
                # Optional trade if auto-trading and FVG execution are enabled.
                fvg_exec_enabled = True
                try:
                    fvg_exec_enabled = bool(getattr(app.state, "bot_state", {}).get("fvg_execution_enabled", False))
                except Exception:
                    fvg_exec_enabled = False
                if settings is not None and getattr(settings, "auto_trade_enabled", False) and fvg_exec_enabled:
                    try:
                        await trading_service.run_paper_cycle_for_symbol(db, symbol, scope=scope)
                    except Exception:
                        pass
                results.append({"tenant_id": tenant_id, "symbol": symbol, "setup": True})
    except Exception as exc:
        results.append({"error": str(exc)})
    return results


async def run_paper_cycles_for_tenants(db: Session, trading_service: Any) -> list[dict[str, Any]]:
    """Run one paper cycle per tenant that has an active paper config.

    Paper cycles never place a broker order. A failure for one tenant is
    caught and reported, so it never stops the other tenants or the live
    cycle in the same pass.
    """
    results: list[dict[str, Any]] = []
    for tenant_id in active_paper_tenant_ids(db):
        set_database_tenant(db, tenant_id)
        try:
            result = await trading_service.run_paper_cycle(
                db,
                scope=TenantScope(tenant_id=tenant_id),
            )
            results.append({"tenant_id": tenant_id, **result})
        except Exception as exc:
            results.append(
                {
                    "tenant_id": tenant_id,
                    "paper": True,
                    "active": False,
                    "error": str(exc),
                    "trade": None,
                    "paper_account": None,
                }
            )
    return results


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
            paper_results = await run_paper_cycles_for_tenants(db, app.state.trading_service)
            app.state.bot_state["last_paper_results"] = paper_results
            try:
                fvg_results = await run_fvg_sell_setup_for_tenants(db, app)
                app.state.bot_state["last_fvg_sell_setup_results"] = fvg_results
            except Exception:
                app.state.bot_state["last_fvg_sell_setup_results"] = []
            app.state.bot_state["last_paper_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["last_paper_error"] = None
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


async def _background_tenant_schedule_loop(app: FastAPI) -> None:
    while True:
        db = SessionLocal()
        try:
            from app.services.tenant_runtime import TenantRuntimeService

            TenantRuntimeService().schedule_due_cycles(db, interval_seconds=60)
        except Exception:
            pass
        finally:
            db.close()
        await asyncio.sleep(60)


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


def intelligence_retention_enabled(settings: Settings) -> bool:
    """Intelligence data retention runs only when the engine is enabled."""
    return bool(getattr(settings, "intelligence_enabled", False))


def _maintenance_enabled(settings: Settings) -> bool:
    """The maintenance loop runs for billing, for intelligence retention, or both."""
    return billing_maintenance_enabled(settings) or intelligence_retention_enabled(settings)


def macro_refresh_enabled(settings: Settings) -> bool:
    """The macro snapshot loop runs only when macro bias is enabled."""
    return bool(getattr(settings, "macro_bias_enabled", False))


async def _background_macro_refresh_loop(app: FastAPI) -> None:
    """Refresh the macro bias snapshot on a schedule in the web process."""
    settings: Settings = app.state.settings
    while macro_refresh_enabled(settings):
        try:
            from app.services.macro_data import MacroDataService

            db = SessionLocal()
            try:
                result = await MacroDataService(settings).refresh(db)
                _log_event(
                    "macro_refresh_ok",
                    cached=bool(result.get("cached")),
                    as_of=str(result.get("as_of") or "")[:10],
                )
            finally:
                db.close()
        except Exception as exc:  # pragma: no cover - safety net for the loop
            _log_event("macro_refresh_failed", error=str(exc))
        await asyncio.sleep(max(60, int(getattr(settings, "macro_refresh_interval_seconds", 21600) or 21600)))


# Intelligence collection: one pass at a time inside this process. Across
# processes on PostgreSQL, the advisory lock in run_intelligence_refresh_once
# does the same job.
_intelligence_refresh_run_lock = threading.Lock()
_INTELLIGENCE_REFRESH_LOCK_KEY = 912_607_412


def intelligence_refresh_enabled(settings: Settings) -> bool:
    """The intelligence loop runs only when the engine is enabled."""
    return bool(getattr(settings, "intelligence_enabled", False))


def _skipped_intelligence_result(reason: str) -> dict[str, Any]:
    return {
        "enabled": reason != "intelligence_disabled",
        "sources": [],
        "due": 0,
        "stored": 0,
        "skipped_items": 0,
        "failed": 0,
        "skipped": 1,
        "reason": reason,
    }


def build_intelligence_candle_reader(app: FastAPI) -> Any:
    """Candle reader for the analysis part of a refresh pass.

    It uses the existing market-data read path on the app. When no read path
    is available the reader is ``None``, and the pass reports that the
    analysis could not run instead of inventing prices. It is also ``None``
    when the analysis may not read candles, for example when the market-data
    provider is MT5: the web process must not open an MT5 session.
    """
    from app.services.intelligence.analysis import analysis_block_reason

    settings = getattr(app.state, "settings", None)
    if settings is not None and analysis_block_reason(settings) is not None:
        return None
    service = getattr(app.state, "trading_service", None)
    getter = getattr(service, "get_market_candles", None)
    if getter is None:
        return None

    async def read_candles(symbol: str, interval: str, limit: int) -> Any:
        return await getter(symbol, interval, limit)

    return read_candles


async def run_intelligence_refresh_once(
    settings: Settings,
    session_factory: Any,
    *,
    fetcher: Any = None,
    read_candles: Any = None,
) -> dict[str, Any]:
    """Run one collection pass over every due source.

    The scheduled loop and the admin endpoint share this function, so a manual
    run does exactly what the schedule does. A provider error is written to a
    health row and never raised to the caller. A pass is skipped when the
    engine is off, and when another pass is already running.
    """
    if not intelligence_refresh_enabled(settings):
        return _skipped_intelligence_result("intelligence_disabled")
    if not _intelligence_refresh_run_lock.acquire(blocking=False):
        return _skipped_intelligence_result("refresh_already_running")
    db = session_factory()
    lock_connection = None
    try:
        bind = db.get_bind()
        if bind.dialect.name == "postgresql":
            lock_connection = bind.connect()
            acquired = lock_connection.execute(
                text("SELECT pg_try_advisory_lock(:key)"),
                {"key": _INTELLIGENCE_REFRESH_LOCK_KEY},
            ).scalar()
            if not acquired:
                return _skipped_intelligence_result("refresh_locked_elsewhere")
        from app.services.intelligence.refresh import refresh_once

        try:
            result = await refresh_once(db, settings, fetcher=fetcher, read_candles=read_candles)
        except Exception as exc:  # noqa: BLE001 - the loop must keep running
            _log_event("intelligence_refresh_failed", error=str(exc))
            result = {
                "enabled": True,
                "sources": [],
                "due": 0,
                "stored": 0,
                "skipped_items": 0,
                "failed": 1,
                "reason": "refresh_failed",
            }
        result["skipped"] = 0
        return result
    finally:
        if lock_connection is not None:
            try:
                lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": _INTELLIGENCE_REFRESH_LOCK_KEY},
                )
            except Exception:  # pragma: no cover - unlock is best effort
                pass
            finally:
                lock_connection.close()
        db.close()
        _intelligence_refresh_run_lock.release()


async def _background_intelligence_refresh_loop(app: FastAPI) -> None:
    """Collect due intelligence sources on a schedule in the web process."""
    settings: Settings = app.state.settings
    read_candles = build_intelligence_candle_reader(app)
    while intelligence_refresh_enabled(settings):
        result = await run_intelligence_refresh_once(settings, SessionLocal, read_candles=read_candles)
        if result.get("skipped"):
            _log_event("intelligence_refresh_skipped", reason=result.get("reason"))
        else:
            _log_event(
                "intelligence_refresh_ok",
                due=result.get("due"),
                stored=result.get("stored"),
                failed=result.get("failed"),
            )
        await asyncio.sleep(max(30, int(getattr(settings, "intelligence_refresh_seconds", 300) or 300)))


async def _background_billing_maintenance_loop(app: FastAPI) -> None:
    """Run trial, dunning and intelligence retention on a schedule."""
    settings: Settings = app.state.settings
    while _maintenance_enabled(settings):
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

    A pass is skipped when billing and intelligence retention are both
    disabled, and when another pass is already running. Inside one process a
    plain lock stops the overlap. On PostgreSQL an advisory lock on a held
    connection stops a second web process from running the same pass at the
    same time.

    The pass also deletes intelligence rows past their retention period when
    the engine is enabled: news and anomalies after 90 days, source health
    after 30 days.
    """
    if not _maintenance_enabled(settings):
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
        result: dict[str, int] = {}
        if billing_maintenance_enabled(settings):
            result.update(billing_service.run_maintenance(db, settings))
        if intelligence_retention_enabled(settings):
            from app.services.intelligence.retention import purge_intelligence_data

            result.update(purge_intelligence_data(db, settings))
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

