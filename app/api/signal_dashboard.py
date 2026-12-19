"""Trading signal dashboard: one pair signal and a remind-me push.

The page shows the live signal for one chosen pair from the same strategy
engine the trading cycle uses. The "Remind me" button queues a short push
notification for the signed-in user and wakes that user's devices.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Callable
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.dashboard import _page_context, _snapshot_dict, templates
from app.config import STRATEGY_TIMEFRAMES
from app.database import SessionLocal
from app.services import push as push_service
from app.services.tenancy import CurrentPrincipal
from app.services.trading import TradingService

_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
SIGNAL_TIMEFRAMES = STRATEGY_TIMEFRAMES


class SignalRemindRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)
    timeframe: str | None = Field(default=None, max_length=10)


def _default_timeframe(settings: Any) -> str:
    value = str(getattr(settings, "effective_strategy_candle_interval", "1h") or "1h").lower()
    return value if value in SIGNAL_TIMEFRAMES else "1h"


def _clean_timeframe(requested: str | None) -> str | None:
    """Return a supported timeframe, or None when the value is not supported."""
    value = (requested or "").strip().lower()
    if not value:
        return None
    return value if value in SIGNAL_TIMEFRAMES else None


def _signal_symbols(settings: Any, trading_service: TradingService) -> list[str]:
    available = list(trading_service.get_available_execution_symbols() or [])
    configured = list(getattr(settings, "effective_mt5_symbols", []) or [])
    symbols = list(dict.fromkeys([*available, *configured]))
    if not symbols:
        primary = getattr(settings, "effective_market_data_symbol", "") or getattr(
            settings, "mt5_symbol", ""
        )
        if primary:
            symbols.append(str(primary))
    return symbols


async def _symbol_snapshot(
    settings: Any,
    trading_service: TradingService,
    db: Session,
    symbol: str,
    timeframe: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    timeout = getattr(settings, "page_snapshot_timeout_seconds", 3.0)

    async def _build() -> Any:
        chosen = timeframe or _default_timeframe(settings)
        if chosen != _default_timeframe(settings):
            builder = getattr(trading_service, "build_snapshot_with_runtime_settings", None)
            if builder is not None:
                runtime_settings = settings.model_copy(update={"strategy_candle_mode": chosen})
                return await builder(db, runtime_settings, symbol)
        return await trading_service.build_snapshot_for_symbol(db, symbol)

    try:
        snapshot = await asyncio.wait_for(_build(), timeout=timeout)
    except TimeoutError:
        return None, "Could not load live market data in time."
    except Exception as exc:
        return None, f"Could not load live market data: {str(exc).strip() or exc.__class__.__name__}"
    return _snapshot_dict(snapshot), None


def build_signal_dashboard_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
    profile_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["signal-dashboard"])

    @router.get("/ui/signal-dashboard", response_class=HTMLResponse, name="ui-signal-dashboard")
    async def signal_dashboard_page(
        request: Request,
        symbol: str | None = Query(default=None, max_length=40),
        timeframe: str | None = Query(default=None, max_length=10),
        _: Any = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        profile_service: Any = Depends(profile_dependency),
    ) -> HTMLResponse:
        context = await _page_context(
            request, db, trading_service, profile_service, "signal-dashboard"
        )
        settings = request.app.state.settings
        symbols = _signal_symbols(settings, trading_service)
        chosen = (symbol or "").strip()
        if chosen not in symbols:
            chosen = symbols[0] if symbols else str(getattr(settings, "mt5_symbol", "") or "")
        chosen_timeframe = _clean_timeframe(timeframe) or _default_timeframe(settings)
        snapshot = None
        snapshot_error = None
        if chosen:
            snapshot, snapshot_error = await _symbol_snapshot(
                settings, trading_service, db, chosen, chosen_timeframe
            )
        context.update(
            {
                "signal_symbols": symbols,
                "signal_timeframes": list(SIGNAL_TIMEFRAMES),
                "selected_symbol": chosen,
                "selected_timeframe": chosen_timeframe,
                "snapshot": snapshot,
                "snapshot_error": snapshot_error,
            }
        )
        return templates.TemplateResponse(
            request=request, name="pages/signal_dashboard.html", context=context
        )

    @router.get("/api/signal-dashboard/signal")
    async def signal_for_symbol(
        request: Request,
        symbol: str = Query(min_length=1, max_length=40),
        timeframe: str | None = Query(default=None, max_length=10),
        _: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        chosen = symbol.strip()
        if chosen not in _signal_symbols(settings, trading_service):
            raise HTTPException(status_code=404, detail="Unknown pair.")
        chosen_timeframe = _default_timeframe(settings)
        if timeframe is not None and timeframe.strip():
            cleaned = _clean_timeframe(timeframe)
            if cleaned is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported timeframe. Use one of: {', '.join(SIGNAL_TIMEFRAMES)}.",
                )
            chosen_timeframe = cleaned
        snapshot, error = await _symbol_snapshot(
            settings, trading_service, db, chosen, chosen_timeframe
        )
        return {"symbol": chosen, "timeframe": chosen_timeframe, "snapshot": snapshot, "error": error}

    @router.post("/api/signal-dashboard/remind")
    async def remind_me(
        payload: SignalRemindRequest,
        request: Request,
        background: BackgroundTasks,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        symbol = payload.symbol.strip()
        if not _SYMBOL_RE.match(symbol) or symbol not in _signal_symbols(settings, trading_service):
            raise HTTPException(status_code=404, detail="Unknown pair.")
        chosen_timeframe = _default_timeframe(settings)
        if payload.timeframe is not None and payload.timeframe.strip():
            cleaned = _clean_timeframe(payload.timeframe)
            if cleaned is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported timeframe. Use one of: {', '.join(SIGNAL_TIMEFRAMES)}.",
                )
            chosen_timeframe = cleaned
        snapshot, error = await _symbol_snapshot(
            settings, trading_service, db, symbol, chosen_timeframe
        )
        if snapshot is None:
            raise HTTPException(
                status_code=503, detail=error or f"No live signal is available for {symbol} now."
            )
        action = str(snapshot.get("suggested_action") or "HOLD").upper()
        confidence = snapshot.get("confidence")
        message = f"{symbol} signal: {action}"
        if confidence is not None:
            message += f", confidence {round(float(confidence) * 100)}%"
        message += ". Open the signal dashboard to review it."
        item = push_service.queue(
            db,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            category="SIGNAL_REMINDER",
            severity="INFO",
            message=message,
            url_path=f"/ui/signal-dashboard?symbol={quote(symbol, safe='')}"
            + (
                f"&timeframe={quote(chosen_timeframe, safe='')}"
                if chosen_timeframe != _default_timeframe(settings)
                else ""
            ),
        )
        # The request session closes before this task runs, so open a new one.
        background.add_task(
            push_service.dispatch_for_user,
            settings,
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            session_factory=SessionLocal,
        )
        return {
            "queued": item.id,
            "symbol": symbol,
            "timeframe": chosen_timeframe,
            "action": action,
            "message": f"Reminder queued for {symbol}: {action} signal.",
        }

    return router
