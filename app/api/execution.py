from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.dependencies import get_trading_service, require_platform_write
from app.database import SessionLocal, get_db
from app.services.bot_runtime import run_paper_cycles_for_tenants, run_fvg_sell_setup_for_tenants
from app.services.observability import ObservabilityStore
from app.services.telegram import TelegramNotifier
from app.services.trading import TradingService


async def _background_trading_loop(app) -> None:
    settings = app.state.settings
    observability: ObservabilityStore = app.state.observability
    previous_cycle_started = monotonic()
    while True:
        cycle_started = monotonic()
        if cycle_started - previous_cycle_started > (settings.poll_interval_seconds * 1.5):
            observability.increment("bot_missed_cycles_total")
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
            if isinstance(result, dict) and result.get("execution_block"):
                block = str(result.get("execution_block", "")).lower()
                if "spread" in block:
                    observability.increment("bot_spread_blowouts_total")
                if "drawdown" in block:
                    observability.increment("bot_drawdown_blocks_total")
                if "rejected" in block:
                    observability.increment("bot_order_rejects_total")
            notifier = getattr(app.state, "telegram_notifier", None)
            if notifier and settings.telegram_enabled:
                await notifier.send_cycle_summary(result)
        except Exception as exc:
            app.state.bot_state["last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["last_error"] = str(exc)
            observability.increment("bot_cycle_failures_total")
        finally:
            db.close()
        await asyncio.sleep(settings.poll_interval_seconds)


async def _background_reconciliation_loop(app) -> None:
    settings = app.state.settings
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
        except Exception as exc:
            app.state.bot_state["reconciliation_last_run"] = datetime.now(UTC).isoformat()
            app.state.bot_state["reconciliation_last_error"] = str(exc)
            observability.increment("bot_reconciliation_failures_total")
        finally:
            db.close()
        await asyncio.sleep(max(15, settings.reconciliation_interval_seconds))


def build_execution_router(
    *,
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["execution"])

    @router.post("/api/bot/pairs")
    async def set_execution_pairs(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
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

    @router.post("/api/bot/pair-volume")
    async def set_execution_pair_volume(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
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

    @router.post("/api/bot/auto-trading")
    async def set_auto_trading(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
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

    @router.post("/api/bot/run")
    async def run_bot(
        request: Request,
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
        _: None = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        try:
            if hasattr(trading_service, "run_auto_cycle"):
                result = await trading_service.run_auto_cycle(db, request_id=x_idempotency_key)
            else:
                result = await trading_service.run_cycle(db, request_id=x_idempotency_key)
            notifier = getattr(request.app.state, "telegram_notifier", None)
            settings = request.app.state.settings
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

    @router.post("/api/settings/mt5-live-order-symbol")
    async def set_mt5_live_order_symbol(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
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

    @router.get("/api/settings/auto-trade-symbols")
    async def get_auto_trade_symbols(
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        return {"items": trading_service.get_auto_trade_toggle_states()}

    @router.post("/api/settings/auto-trade-symbol")
    async def set_auto_trade_symbol(
        request: Request,
        _: None = Depends(require_platform_write),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        symbol = str(payload.get("symbol", "")).strip()
        if not symbol:
            raise HTTPException(status_code=400, detail="'symbol' is required.")
        enabled_raw = payload.get("enabled")
        if not isinstance(enabled_raw, bool):
            raise HTTPException(status_code=400, detail="'enabled' must be boolean.")
        try:
            updated = trading_service.set_auto_trade_symbol_enabled(symbol, enabled_raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "updated": updated,
            "items": trading_service.get_auto_trade_toggle_states(),
        }

    return router
