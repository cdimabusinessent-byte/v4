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
from sqlalchemy.orm import Session, sessionmaker

from app.api.dashboard import _page_context, _snapshot_dict, templates
from app.config import PUBLIC_FALLBACK_SYMBOL, STRATEGY_TIMEFRAMES
from app.database import SessionLocal
from app.services import push as push_service
from app.services.tenancy import CurrentPrincipal
from app.services.plans import tenant_plan_payload
from app.services.trading import TradingService

_SYMBOL_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def _is_metals_pair(symbol: str) -> bool:
    value = (symbol or "").upper()
    return any(token in value for token in ("XAU", "XAG", "GOLD", "SILVER"))
SIGNAL_TIMEFRAMES = STRATEGY_TIMEFRAMES


def _execution_symbols(
    trading_service: TradingService,
    context: dict[str, Any] | None = None,
    db: Session | None = None,
    tenant_id: Any = None,
) -> list[str]:
    """Return the saved execution pairs, or an empty list when none are known."""
    values = (context or {}).get("selected_execution_symbols")
    if not values and hasattr(trading_service, "get_selected_execution_symbols"):
        try:
            values = trading_service.get_selected_execution_symbols()
        except Exception:
            values = []
    if not values and db is not None and tenant_id is not None:
        try:
            from app.models import TenantRuntimeState
            import json as _json

            state = db.get(TenantRuntimeState, tenant_id)
            if state is not None:
                parsed = _json.loads(state.selected_symbols_json or "[]")
                if isinstance(parsed, list):
                    values = parsed
        except Exception:
            values = []
    return [str(item).strip() for item in (values or []) if str(item).strip()]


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


def _signal_symbols(settings: Any, db: Any = None) -> list[str]:
    # Read from the same source the chart uses: the active MT5 profile's full
    # symbol list when one exists, otherwise the configured MT5 symbols plus
    # the public fallback symbol. This keeps the dashboard in sync with the
    # chart without requiring the user to pick a pair manually.
    profile_symbols: list[str] = []
    if db is not None:
        try:
            from app.models import Mt5Profile
            from sqlalchemy import select
            rows = db.scalars(select(Mt5Profile).where(Mt5Profile.is_active.is_(True))).all()
            for row in rows:
                for sym in (row.symbols_csv or "").split(","):
                    value = sym.strip()
                    if value:
                        profile_symbols.append(value)
        except Exception:
            profile_symbols = []
    configured = list(getattr(settings, "effective_mt5_symbols", []) or [])
    symbols = [
        str(item).strip()
        for item in dict.fromkeys([*profile_symbols, *configured, PUBLIC_FALLBACK_SYMBOL])
        if str(item or "").strip()
    ]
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
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        profile_service: Any = Depends(profile_dependency),
    ) -> HTMLResponse:
        context = await _page_context(
            request, db, trading_service, profile_service, "signal-dashboard"
        )
        settings = request.app.state.settings
        plan_payload = tenant_plan_payload(db, principal.tenant_id)
        plan_code = str((plan_payload.get("plan") or {}).get("code") or "PAPER").upper()
        is_paper = plan_code == "PAPER"

        # Paper accounts get a 14-day signal trial. Start it on first visit.
        from datetime import UTC, datetime, timedelta
        from app.models import Subscription
        subscription = db.get(Subscription, principal.tenant_id)
        signal_trial_active = True
        signal_trial_expired = False
        signal_trial_days_left = None
        if is_paper:
            if subscription is not None and subscription.trial_ends_at is None:
                subscription.trial_ends_at = datetime.now(UTC) + timedelta(days=14)
                subscription.trial_used = True
                db.add(subscription)
                db.commit()
            if subscription is not None and subscription.trial_ends_at is not None:
                ends_at = subscription.trial_ends_at
                if ends_at.tzinfo is None:
                    ends_at = ends_at.replace(tzinfo=UTC)
                remaining = ends_at - datetime.now(UTC)
                signal_trial_days_left = max(0, remaining.days)
                if remaining.total_seconds() <= 0:
                    signal_trial_active = False
                    signal_trial_expired = True

        symbols = _signal_symbols(settings, db)
        # Exclude gold and silver pairs from the Paper signal trial.
        if is_paper:
            symbols = [s for s in symbols if not _is_metals_pair(s)]
        # No configured/available symbols means we fall back to the default
        # trading symbol, which must be mapped per provider to load.
        provider_aware = not bool(symbols)
        chosen = (symbol or "").strip()
        if chosen not in symbols:
            chosen = symbols[0] if symbols else (getattr(settings, "effective_market_data_symbol", "") or PUBLIC_FALLBACK_SYMBOL)
        chosen_timeframe = _clean_timeframe(timeframe) or _default_timeframe(settings)
        snapshot = None
        snapshot_error = None
        selected_execution_symbols = _execution_symbols(
            trading_service, context, db=db, tenant_id=principal.tenant_id
        )
        pair_upgrade_required = bool(chosen) and bool(selected_execution_symbols) and chosen not in selected_execution_symbols
        # Block signal loading for expired Paper trials.
        if is_paper and signal_trial_expired:
            snapshot = None
            snapshot_error = "Your 14-day signal trial has ended. Upgrade to Trader to keep viewing signals."
        elif pair_upgrade_required:
            snapshot = None
            snapshot_error = None
        elif chosen:
            snapshot, snapshot_error = await _symbol_snapshot(
                settings, trading_service, db, chosen, chosen_timeframe
            )
        context.update(
            {
                "signal_symbols": symbols,
                "signal_timeframes": list(SIGNAL_TIMEFRAMES),
                "selected_symbol": chosen,
                "selected_timeframe": chosen_timeframe,
                "signal_chart_provider_aware": provider_aware,
                "snapshot": snapshot,
                "snapshot_error": snapshot_error,
                "signal_trial_active": signal_trial_active,
                "signal_trial_expired": signal_trial_expired,
                "signal_trial_days_left": signal_trial_days_left,
                "signal_trial_is_paper": is_paper,
                "pair_upgrade_required": pair_upgrade_required,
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
        if chosen not in _signal_symbols(settings, db):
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

    @router.get("/api/signals/opportunities")
    @router.get("/api/signal-dashboard/opportunities")
    async def signal_opportunities(
        request: Request,
        timeframe: str | None = Query(default=None, max_length=10),
        symbols: str | None = Query(default=None, max_length=4000),
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        trading_service: TradingService = Depends(trading_dependency),
    ) -> dict[str, Any]:
        """Cross-pair signal list for the mobile Signals screen.

        Returns one entry per available pair, each with the same snapshot the
        single-pair endpoint returns. The backend stays the source of truth;
        the browser only renders the list.
        """
        settings = request.app.state.settings
        available_symbols = _signal_symbols(settings, db)
        requested_symbols = [item.strip() for item in (symbols or "").split(",") if item.strip()]
        if requested_symbols:
            available_set = set(available_symbols)
            symbols = [item for item in requested_symbols if item in available_set]
        else:
            symbols = list(available_symbols)
        selected_execution_symbols = _execution_symbols(
            trading_service, db=db, tenant_id=principal.tenant_id
        )
        chosen_timeframe = _default_timeframe(settings)
        if timeframe is not None and timeframe.strip():
            cleaned = _clean_timeframe(timeframe)
            if cleaned is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported timeframe. Use one of: {', '.join(SIGNAL_TIMEFRAMES)}.",
                )
            chosen_timeframe = cleaned

        # Each snapshot runs in its own session. A SQLAlchemy Session is not
        # safe to share across concurrent tasks.
        session_factory = sessionmaker(
            bind=db.get_bind(), expire_on_commit=False
        )

        async def _one(symbol: str) -> dict[str, Any]:
            if selected_execution_symbols and symbol not in selected_execution_symbols:
                return {
                    "symbol": symbol,
                    "timeframe": chosen_timeframe,
                    "snapshot": None,
                    "error": None,
                    "upgrade_required": True,
                }
            with session_factory() as session:
                snapshot, error = await _symbol_snapshot(
                    settings, trading_service, session, symbol, chosen_timeframe
                )
            return {
                "symbol": symbol,
                "timeframe": chosen_timeframe,
                "snapshot": snapshot,
                "error": error,
            }

        results = await asyncio.gather(*(_one(s) for s in symbols), return_exceptions=True)
        items: list[dict[str, Any]] = []
        for symbol, result in zip(symbols, results):
            if isinstance(result, Exception):
                items.append(
                    {
                        "symbol": symbol,
                        "timeframe": chosen_timeframe,
                        "snapshot": None,
                        "error": str(result).strip() or result.__class__.__name__,
                    }
                )
            else:
                items.append(result)
        return {"timeframe": chosen_timeframe, "items": items}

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
        if not _SYMBOL_RE.match(symbol) or symbol not in _signal_symbols(settings, db):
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
