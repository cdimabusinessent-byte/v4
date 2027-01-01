from __future__ import annotations

import asyncio
import csv
import io
import json
import time
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import PUBLIC_FALLBACK_SYMBOL, STRATEGY_TIMEFRAMES
from app.domain.strategy.engine import strategy_catalog_names
from app.services.billing import billing_context, provider_options, trial_available
from app.services.api_keys import API_KEY_SCOPES, list_keys
from app.services.notifications import NOTICE_CATEGORIES, get_preferences, list_notifications
from app.services import alert_rules as alert_rule_service
from app.services.members import list_invites, list_members
from app.services.dashboard import DashboardService
from app.services.credits import BUCKETS as CREDIT_BUCKETS, CREDIT_COSTS, TOPUP_PACKS, balances as credit_balances, consume_credits, cost_for, require_credits, used_this_month
from app.services.entitlements import PlanRequired, require_feature, usage_for
from app.services.ai_companion import AiCompanionService
from app.services.plans import FEATURE_LABELS, PLAN_CATALOG, PLAN_NAMES, billing_plan_payload, public_plan_payload, tenant_plan_payload
from app.services.mt5_profiles import Mt5ProfileService
from app.services.static_assets import static_url
from app.services.trading import TradingService
from app.services.tenancy import CurrentPrincipal
from app.api.dependencies import require_scoped_write


templates = Jinja2Templates(directory="app/templates")
from app.domain.strategy.engine import strategy_display_name as _strategy_display_name
templates.env.filters["strategy_display_name"] = _strategy_display_name
templates.env.globals["static_url"] = static_url

# Short-lived in-memory cache for market candles so watchlist sparklines and
# charts do not re-hit providers on every page load. Stored per app instance
# (app.state) so tests with separate apps stay isolated.
_CANDLE_CACHE_TTL_SECONDS = 60.0
# The worker writes 100 bars per symbol and interval to the shared cache.
SHARED_CACHE_MAX_BARS = 100
SHARED_CACHE_MAX_AGE_SECONDS = 900


def _candle_cache_get(app_state: Any, key: tuple[str, str, int]) -> list[Any] | None:
    cache = getattr(app_state, "candle_cache", None)
    if not isinstance(cache, dict):
        return None
    entry = cache.get(key)
    if entry is None:
        return None
    if (time.monotonic() - entry[0]) > _CANDLE_CACHE_TTL_SECONDS:
        cache.pop(key, None)
        return None
    return entry[1]


def _candle_cache_set(app_state: Any, key: tuple[str, str, int], value: list[Any]) -> None:
    cache = getattr(app_state, "candle_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        setattr(app_state, "candle_cache", cache)
    if len(cache) > 500:
        cache.clear()
    cache[key] = (time.monotonic(), value)


def _platform_admin_visible(principal: Any, settings: Any) -> bool:
    """True only when the platform admin role and its setting are both on."""
    return bool(
        principal is not None
        and str(getattr(principal, "role", "")) == "PLATFORM_ADMIN"
        and bool(getattr(settings, "saas_platform_admin_enabled", False))
    )


def _cache_symbol(symbol: str) -> str:
    """Plain six-letter pair for a broker symbol such as EURUSDz."""
    from app.services.intelligence.currency_strength import parse_pair

    text = "".join(ch for ch in str(symbol).upper() if ch.isalpha())
    return text[:6] if parse_pair(symbol) else str(symbol).strip().upper()


def _shared_cache_candles(
    request: Any,
    db: Session,
    symbol: str,
    interval: str,
    limit: int,
) -> list[dict[str, Any]] | None:
    """Read the worker-written candle cache. ``None`` when it cannot serve.

    The shared cache lets a chart load without opening a broker session in the
    web process. A missing or stale row returns ``None`` and the caller falls
    back to the live provider.
    """
    settings = request.app.state.settings
    if not bool(getattr(settings, "intelligence_candle_cache_enabled", True)):
        return None
    if limit > SHARED_CACHE_MAX_BARS:
        return None
    from app.services.intelligence.candle_cache import load_candles

    max_age = int(
        getattr(settings, "intelligence_candle_cache_max_age_seconds", SHARED_CACHE_MAX_AGE_SECONDS)
        or SHARED_CACHE_MAX_AGE_SECONDS
    )
    candidates = [str(symbol).strip()]
    alias = _cache_symbol(symbol)
    if alias and alias != candidates[0]:
        candidates.append(alias)
    for key in candidates:
        loaded = load_candles(db, key, interval, max_age_seconds=max_age)
        if not loaded.get("ok"):
            continue
        rows = list(loaded["candles"])[-max(1, int(limit)) :]
        candles: list[dict[str, Any]] = []
        for row in rows:
            try:
                candles.append(
                    {
                        "time": row[0],
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]) if len(row) > 5 and row[5] is not None else 0.0,
                    }
                )
            except (TypeError, ValueError, IndexError):
                continue
        if candles:
            return candles
    return None

# Only these two pages show live market snapshots. Other signed-in pages do
# not wait on the market-data request. The snapshot has a short time limit
# here so a slow provider never holds up the page.
_SNAPSHOT_PAGES = {"command-center", "market-intelligence", "today"}


# UI-1 number and time helpers. One place, used everywhere. A missing
# value is always the em dash, never a zero the browser invented.
def _fmt_price(value: Any) -> str:
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:,.5f}" if 0 < abs(number) < 100 else f"{number:,.2f}"


def _fmt_percent(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_duration(seconds: Any) -> str:
    if seconds is None:
        return "—"
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return "—"
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m {total % 60:02d}s"
    return f"{total // 3600}h {(total % 3600) // 60}m"


templates.env.filters["fmt_price"] = _fmt_price
templates.env.filters["fmt_percent"] = _fmt_percent
templates.env.filters["fmt_money"] = _fmt_money
templates.env.filters["fmt_duration"] = _fmt_duration


def _snapshot_dict(snapshot: Any) -> dict[str, Any]:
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
        "stop_loss": snapshot.stop_loss,
        "take_profit": snapshot.take_profit,
        "strategy_names": snapshot.strategy_names,
        "strategy_details": snapshot.strategy_details,
        "pro_analysis_gate_blocked": snapshot.pro_analysis_gate_blocked,
        "pro_analysis_gate_reasons": snapshot.pro_analysis_gate_reasons,
        "pro_analysis_session_name": snapshot.pro_analysis_session_name,
        "pro_analysis_rr": snapshot.pro_analysis_rr,
        "strategy_session_allowed": getattr(snapshot, "strategy_session_allowed", True),
        "news_stand_aside": getattr(snapshot, "news_stand_aside", False),
        "news_stand_aside_reason": getattr(snapshot, "news_stand_aside_reason", None),
        "macro_bias": snapshot.macro_bias,
        "macro_bias_allowed": snapshot.macro_bias_allowed,
        "macro_bias_available": snapshot.macro_bias_available,
        "macro_bias_source": snapshot.macro_bias_source,
        "macro_as_of": snapshot.macro_as_of,
        "macro_stale": snapshot.macro_stale,
        "macro_proxy": snapshot.macro_proxy,
    }


def _plan_trial_state(db: Session, tenant_id: str, settings: Any) -> dict[str, Any] | None:
    """Server-computed trial countdown for the Home and Billing banners."""
    from datetime import UTC, datetime
    from app.models import Subscription

    try:
        subscription = db.get(Subscription, tenant_id)
    except Exception:
        return None
    if subscription is None or str(subscription.status or "").upper() != "TRIALING":
        return None
    ends = subscription.trial_ends_at
    if ends is None:
        return None
    if ends.tzinfo is None:
        ends = ends.replace(tzinfo=UTC)
    seconds = max(0.0, (ends - datetime.now(UTC)).total_seconds())
    days_left = max(0, int((seconds + 86399) // 86400))
    return {
        "status": "TRIALING",
        "ends_at": ends.isoformat(),
        "days_left": days_left,
        "trial_days": int(getattr(settings, "billing_trial_days", 14) or 14),
    }


def _trial_entry_available(db: Session, tenant_id: str) -> bool:
    try:
        return bool(trial_available(db, tenant_id))
    except Exception:
        return False


def _notification_inbox(db: Session, scope: Any) -> dict[str, Any]:
    try:
        return list_notifications(db, scope)
    except Exception:
        return {"notifications": [], "unread_count": 0}


def _onboarding_steps(db: Session, tenant_id: str) -> dict[str, Any]:
    """Home checklist derived from real tenant activity, not browser storage."""
    from sqlalchemy import func, select as _select
    from app.models import AiConversation, PaperAccount, SignalJournal, Subscription, TenantEntitlement
    from app.services.tenancy import set_database_tenant

    def count(model: Any) -> int:
        try:
            set_database_tenant(db, tenant_id)
            return int(
                db.scalar(
                    _select(func.count()).select_from(model).where(model.tenant_id == tenant_id)
                )
                or 0
            )
        except Exception:
            return 0

    paper_done = count(PaperAccount) > 0
    signal_done = count(SignalJournal) > 0
    companion_done = count(AiConversation) > 0
    trial_done = False
    try:
        set_database_tenant(db, tenant_id)
        entitlement = db.get(TenantEntitlement, tenant_id)
        subscription = db.get(Subscription, tenant_id)
        plan_code = str(getattr(entitlement, "plan_code", "") or "").upper()
        trial_done = (bool(plan_code) and plan_code != "PAPER") or bool(
            subscription is not None and str(subscription.status or "").upper() == "TRIALING"
        )
    except Exception:
        trial_done = False
    steps = [
        {"key": "paper", "title": "Open a paper account", "href": "/ui/paper-ledger", "action": "Open Paper Ledger", "done": paper_done},
        {"key": "signal", "title": "Review one signal", "href": "/ui/signal-dashboard", "action": "Open signals", "done": signal_done},
        {"key": "companion", "title": "Ask Beacon AI one question", "href": "/ui/companion", "action": "Ask Beacon AI", "done": companion_done},
        {"key": "trial", "title": "Start your Trader trial", "href": "/ui/billing", "action": "See plans", "done": trial_done},
    ]
    return {
        "steps": steps,
        "done": sum(1 for step in steps if step["done"]),
        "total": len(steps),
        "complete": all(step["done"] for step in steps),
    }


async def _page_context(
    request: Request,
    db: Session,
    trading_service: TradingService,
    profile_service: Mt5ProfileService,
    active_page: str,
) -> dict[str, Any]:
    settings = request.app.state.settings
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, CurrentPrincipal):
        raise HTTPException(status_code=401, detail="Authentication required.")
    context = DashboardService.ui_context(db, request.app.state, principal.tenant_id)
    profiles = profile_service.list_profiles(db, principal.scope)
    active_profile = next((item for item in profiles if item.get("is_active")), None)
    # The snapshot must use the tenant's own active MT5 profile, never the
    # process .env account. The local desktop tenant (no profiles) keeps the
    # old .env behaviour; a hosted tenant with no active profile gets a note.
    runtime_settings = settings.model_copy()
    profile_error = None
    if active_profile is not None:
        try:
            profile_service.apply_active_profile(
                db, runtime_settings=runtime_settings, scope=principal.scope
            )
        except Exception as exc:
            profile_error = f"Could not load the active MT5 profile: {str(exc).strip() or exc.__class__.__name__}"
    snapshot = None
    snapshot_error = None
    symbol_indications: list[dict[str, Any]] = []
    if active_page in _SNAPSHOT_PAGES:
        snapshot_builder = getattr(trading_service, "build_snapshot_with_runtime_settings", None)
        if active_profile is not None and profile_error is not None:
            snapshot_error = profile_error
        elif active_profile is None and str(principal.tenant_id) != "local":
            snapshot_error = (
                "No active MT5 profile. Activate an MT5 profile in Administration "
                "to load the live snapshot."
            )
        elif active_profile is not None and snapshot_builder is None:
            snapshot_error = "Could not load the live snapshot for the active MT5 profile."
        else:
            try:
                timeout = getattr(settings, "page_snapshot_timeout_seconds", 3.0)
                if active_profile is not None:
                    snapshot_coro = snapshot_builder(db, runtime_settings)
                else:
                    snapshot_coro = trading_service.build_snapshot(db)
                snapshot = _snapshot_dict(await asyncio.wait_for(snapshot_coro, timeout=timeout))
            except TimeoutError:
                # The page still renders at once with a clear note. Do not store
                # this page speed cap as a system error for every other page.
                snapshot_error = "Could not load live market data in time."
            except Exception as exc:
                snapshot_error = f"Could not load live market data: {str(exc).strip() or exc.__class__.__name__}"
                request.app.state.bot_state["last_error"] = snapshot_error

    selected_symbols = None
    try:
        from app.models import TenantRuntimeState

        runtime_state = db.get(TenantRuntimeState, principal.tenant_id)
        if runtime_state is not None:
            import json as _json

            parsed = _json.loads(runtime_state.selected_symbols_json or "[]")
            if isinstance(parsed, list) and parsed:
                selected_symbols = [str(item).strip() for item in parsed if str(item).strip()]
    except Exception:
        selected_symbols = None
    if not selected_symbols:
        selected_symbols = (
            trading_service.get_selected_execution_symbols()
            if hasattr(trading_service, "get_selected_execution_symbols")
            else list(settings.effective_mt5_symbols)
        )
    # Keep the in-memory service and bot_state in sync with the saved choice.
    try:
        if hasattr(trading_service, "set_selected_execution_symbols") and selected_symbols:
            trading_service.set_selected_execution_symbols(selected_symbols)
    except Exception:
        pass
    request.app.state.bot_state["selected_execution_symbols"] = selected_symbols
    if snapshot_error is None and runtime_settings.effective_market_data_provider == "mt5" and hasattr(trading_service, "build_snapshot_for_symbol"):
        page_timeout = getattr(settings, "page_snapshot_timeout_seconds", 3.0)
        for symbol in runtime_settings.effective_mt5_symbols:
            try:
                if active_profile is not None and hasattr(trading_service, "build_snapshot_with_runtime_settings"):
                    item_snapshot = await asyncio.wait_for(
                        trading_service.build_snapshot_with_runtime_settings(
                            db, runtime_settings, market_data_symbol=symbol
                        ),
                        timeout=page_timeout,
                    )
                else:
                    item_snapshot = await asyncio.wait_for(
                        trading_service.build_snapshot_for_symbol(db, symbol),
                        timeout=page_timeout,
                    )
                symbol_indications.append(_snapshot_dict(item_snapshot))
            except asyncio.TimeoutError:
                symbol_indications.append({"symbol": symbol, "suggested_action": "UNAVAILABLE", "error": "Could not load live market data in time."})
            except Exception as exc:
                symbol_indications.append({"symbol": symbol, "suggested_action": "UNAVAILABLE", "error": str(exc)})
    # "Current opportunity" should reflect the best actionable opportunity
    # across all symbols, not only the primary pair.
    best_opportunity = None
    for item in symbol_indications:
        if item.get("suggested_action") in {"BUY", "SELL"}:
            if best_opportunity is None or float(item.get("confidence") or 0.0) > float(best_opportunity.get("confidence") or 0.0):
                best_opportunity = item
    if best_opportunity is not None:
        snapshot = best_opportunity

    macro_snapshot = None
    candle_cache = None
    if active_page == "market-intelligence":
        try:
            from app.services.macro_data import MacroDataService

            macro_snapshot = MacroDataService(settings).latest(db)
        except Exception:
            macro_snapshot = None
        try:
            from datetime import datetime, timezone

            from app.services.intelligence.candle_cache import load_candles

            now = datetime.now(timezone.utc)
            rows: list[dict[str, Any]] = []
            fresh_count = stale_count = missing_count = 0
            oldest_age: float | None = None
            for sym in (runtime_symbols or []):
                loaded = None
                for key in (str(sym).strip(), _cache_symbol(sym)):
                    candidate = load_candles(
                        db,
                        key,
                        "1h",
                        max_age_seconds=SHARED_CACHE_MAX_AGE_SECONDS,
                        now=now,
                    )
                    if loaded is None or (not loaded.get("ok") and candidate.get("ok")):
                        loaded = candidate
                    if candidate.get("ok"):
                        break
                if loaded is None:
                    loaded = {"ok": False, "reason": "cache_miss", "as_of": None, "age_seconds": None, "candles": []}
                reason = loaded.get("reason") or ("fresh" if loaded.get("ok") else "cache_miss")
                if reason == "cache_miss" or not (loaded.get("candles") or []):
                    missing_count += 1
                elif loaded.get("ok"):
                    fresh_count += 1
                else:
                    stale_count += 1
                age = loaded.get("age_seconds")
                if age is not None and (oldest_age is None or age > oldest_age):
                    oldest_age = age
                rows.append(
                    {
                        "symbol": sym,
                        "ok": bool(loaded.get("ok")),
                        "reason": reason,
                        "as_of": loaded.get("as_of"),
                        "age_seconds": age,
                        "bars": len(loaded.get("candles") or []),
                    }
                )
            candle_cache = {
                "rows": rows,
                "fresh": fresh_count,
                "stale": stale_count,
                "missing": missing_count,
                "oldest_age_seconds": oldest_age,
            }
        except Exception:
            candle_cache = None

    if active_profile:
        runtime_symbols = active_profile.get("symbols") or settings.effective_mt5_symbols
        runtime_symbol = active_profile.get("primary_symbol") or (runtime_symbols[0] if runtime_symbols else settings.mt5_symbol)
    else:
        # Paper/default accounts keep the configured MT5 symbols and also offer
        # a public fallback symbol so the chart can load without a profile.
        runtime_symbols = list(dict.fromkeys([*settings.effective_mt5_symbols, PUBLIC_FALLBACK_SYMBOL]))
        runtime_symbol = settings.effective_market_data_symbol or runtime_symbols[0]
    context.update(
        {
            "request": request,
            "settings": settings,
            "bot_state": request.app.state.bot_state,
            "active_page": active_page,
            "snapshot": snapshot,
            "snapshot_error": snapshot_error,
            "symbol_indications": symbol_indications,
            "strategy_catalog": trading_service.get_strategy_catalog() if hasattr(trading_service, "get_strategy_catalog") else [],
            "selected_execution_symbols": selected_symbols,
            "symbol_execution_volumes": trading_service.get_symbol_execution_volumes() if hasattr(trading_service, "get_symbol_execution_volumes") else {},
            "auto_trade_toggle_states": trading_service.get_auto_trade_toggle_states() if hasattr(trading_service, "get_auto_trade_toggle_states") else [],
            "signal_engine_states": [
                {"symbol": sym, "direction": trading_service._last_signal_by_symbol.get(sym, "none"), "confidence": trading_service._last_signal_confidence.get(sym, 0.0)}
                for sym in (selected_symbols or [])
            ] if hasattr(trading_service, "_last_signal_by_symbol") else [],
            "dashboard_mt5_symbols": runtime_symbols,
            "dashboard_mt5_primary_symbol": runtime_symbol,
            "dashboard_mt5_chart_provider_aware": active_profile is None and runtime_symbol in {PUBLIC_FALLBACK_SYMBOL, (settings.trading_symbol or PUBLIC_FALLBACK_SYMBOL)},
            "dashboard_chart_fallback_symbol": PUBLIC_FALLBACK_SYMBOL,
            "dashboard_chart_timeframes": list(STRATEGY_TIMEFRAMES),
            "mt5_profiles": profiles,
            "mt5_profile_encryption_ready": profile_service.encryption_ready,
            "current_principal": principal,
            # The plan snapshot the shell reads. One payload, no joins in the
            # template, and the same shape the API returns.
            "plan": tenant_plan_payload(db, principal.tenant_id),
            "plan_trial": _plan_trial_state(db, principal.tenant_id, settings),
            "trial_entry_available": _trial_entry_available(db, principal.tenant_id),
            "trial_days": int(getattr(settings, "billing_trial_days", 14) or 14),
            "onboarding": _onboarding_steps(db, principal.tenant_id),
            "notifications_inbox": _notification_inbox(db, principal.scope),
            "credit_balances": credit_balances(db, principal.scope),
            "plan_names": PLAN_NAMES,
            "feature_labels": FEATURE_LABELS,
            "macro_snapshot": macro_snapshot,
            "macro_bias_enabled": bool(getattr(settings, "macro_bias_enabled", False)),
            "candle_cache": candle_cache,
        }
    )
    return context


def build_dashboard_router(
    *,
    operator_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any],
    profile_dependency: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["institutional-ui"])

    pages = {
        "/ui/paper-ledger": ("paper-ledger", "pages/paper_ledger.html"),
        "/ui/signal-tickets": ("signal-tickets", "pages/signal_tickets.html"),
        "/ui/alerts": ("alerts", "pages/alerts.html"),
        "/ui/companion": ("companion", "pages/companion.html"),
        "/ui/command-center": ("command-center", "pages/command_center.html"),
        "/ui/market-intelligence": ("market-intelligence", "pages/market_intelligence.html"),
        "/ui/strategies": ("strategies", "pages/strategies.html"),
        "/ui/portfolio-risk": ("portfolio-risk", "pages/portfolio_risk.html"),
        "/ui/positions-execution": ("positions-execution", "pages/positions_execution.html"),
        "/ui/signal-journals": ("signal-journals", "pages/signal_journals.html"),
        "/ui/research-lab": ("research-lab", "pages/research_lab.html"),
        "/ui/operations": ("operations", "pages/operations.html"),
        "/ui/administration": ("administration", "pages/administration.html"),
        "/ui/billing": ("billing", "pages/billing.html"),
        "/ui/members": ("members", "pages/members.html"),
        "/ui/account": ("account", "pages/account.html"),
    }

    async def render_page(
        page_id: str,
        template_name: str,
        request: Request,
        db: Session,
        trading_service: TradingService,
        profile_service: Mt5ProfileService,
    ) -> HTMLResponse:
        context = await _page_context(request, db, trading_service, profile_service, page_id)
        if page_id == "companion":
            scope = context["current_principal"].scope
            symbol_param = (request.query_params.get("symbol") or "").strip()
            if symbol_param:
                context["dashboard_mt5_primary_symbol"] = symbol_param
            companion = AiCompanionService(request.app.state.settings)
            locked = False
            try:
                require_feature(db, scope, "ai.companion")
            except PlanRequired:
                locked = True
            voice_options = companion.voice_options(db, scope)
            voice_usage = companion.voice_usage_snapshot(db, scope)
            voice_prefs = companion.get_preferences(db, scope)
            voice_available = bool(voice_options.get("available")) and (
                not locked or bool(voice_options.get("trial"))
            )
            context.update(
                {
                    "companion_locked": locked,
                    "companion_available": companion.is_enabled(),
                    "companion_voice_available": voice_available,
                    "companion_voice_trial": bool(locked and voice_options.get("trial")),
                    "companion_voice_options": voice_options,
                    "companion_voice_usage": voice_usage,
                    "companion_voice_prefs": voice_prefs,
                    "companion_usage": usage_for(db, scope, "ai_messages_per_month"),
                    "companion_enabled_usage": companion.usage_snapshot(db, scope),
                    "companion_unlock_plans": [
                        code for code, spec in PLAN_CATALOG.items() if "ai.companion" in spec.features
                    ],
                    "companion_suggestions": [
                        "How much am I risking now?",
                        "Why did Beacon not take that signal?",
                        "What is happening with EURUSD?",
                        "Teach me how position sizing works.",
                        "Teach me forex step by step",
                    ],
                    "companion_modes": ["advice", "market", "education", "chat"],
                    "companion_personalities": ["mentor", "professional", "friendly", "strategist"],
                }
            )
        if page_id == "billing":
            scope = context["current_principal"].scope
            ordered = sorted(PLAN_CATALOG.values(), key=lambda spec: spec.sort_order)
            context.update(
                {
                    "plans": billing_plan_payload(),
                    "usage": usage_for(db, scope, "research_runs_per_month"),
                    "unlock_plans": {
                        feature: [spec.name for spec in ordered if feature in spec.features]
                        for feature in FEATURE_LABELS
                    },
                    "billing": billing_context(db, scope.tenant_id),
                    "providers": provider_options(request.app.state.settings),
                    "credit_buckets": list(CREDIT_BUCKETS),
                    "topup_packs": [dict(p) for p in TOPUP_PACKS],
                    "credit_used": used_this_month(db, scope.tenant_id),
                    "credit_costs": [
                        {"action": action, "bucket": cost[0], "cost": cost[1]}
                        for action, cost in sorted(CREDIT_COSTS.items())
                    ],
                }
            )
        if page_id == "account":
            scope = context["current_principal"].scope
            try:
                keys = list_keys(db, context["current_principal"])['keys']
                has_api_access = 'api.access' in context['plan'].get('features', [])
            except Exception:
                keys = []
                has_api_access = 'api.access' in context['plan'].get('features', [])
            context.update({"api_keys": keys, "has_api_access": has_api_access, "notices": list_notifications(db, scope), "api_key_scopes": sorted(API_KEY_SCOPES)})
        if page_id == "strategies":
            scope = context["current_principal"].scope
            config_service = getattr(request.app.state, "strategy_config_service", None)
            scorecard_service = getattr(request.app.state, "tenant_scorecard_service", None)
            if config_service is not None:
                config_service.ensure_beacon_default(db, scope)
                rows = config_service.list_configs(db, scope)
                active_paper = next(
                    (row for row in rows if row["track"] == "user_paper" and row["status"] == "active"),
                    None,
                )
                live_config = next((row for row in rows if row["track"] == "beacon_default"), None)
                paper_configs = [row for row in rows if row["track"] == "user_paper"]
                user_live_configs = [row for row in rows if row["track"] == "user_live"]
                if scorecard_service is not None:
                    if live_config is not None:
                        live_config["scorecard"] = scorecard_service.get_scorecard(db, scope, int(live_config["id"]))
                    for row in paper_configs:
                        row["scorecard"] = scorecard_service.get_scorecard(db, scope, int(row["id"]))
                    for row in user_live_configs:
                        row["scorecard"] = scorecard_service.get_scorecard(db, scope, int(row["id"]))
                live_profiles = profile_service.list_profiles(db, scope)
                profiles_by_id = {int(item["id"]): item for item in live_profiles if item.get("id") is not None}
                for row in user_live_configs:
                    profile = profiles_by_id.get(int(row["mt5_profile_id"])) if row.get("mt5_profile_id") else None
                    row["profile"] = profile
                    row["profile_label"] = profile.get("label") if profile else None
                    row["profile_trade_mode_label"] = profile.get("verified_trade_mode_label") if profile else None
                plan_payload = context.get("plan") or {}
                plan_features = plan_payload.get("features") or []
                live_allowed = (
                    "exec.live" in plan_features
                    and str(plan_payload.get("status") or "ACTIVE").upper() == "ACTIVE"
                )
                context.update(
                    {
                        "live_config": live_config,
                        "paper_configs": paper_configs,
                        "user_live_configs": user_live_configs,
                        "active_paper_config": active_paper,
                        "strategy_catalog_names": strategy_catalog_names(),
                        "mt5_profiles": live_profiles,
                        "live_allowed": live_allowed,
                    }
                )
        if page_id == "signal-tickets":
            from app.models import TenantRuntimeState

            tenant_id = context["current_principal"].tenant_id
            runtime = db.get(TenantRuntimeState, tenant_id)
            context.update(
                {
                    "manual_signal_enabled": bool(getattr(runtime, "manual_signal_enabled", False)),
                    "manual_signal_flag": bool(getattr(request.app.state.settings, "manual_signal_execution_enabled", False)),
                    "manual_signal_default_risk": float(getattr(request.app.state.settings, "manual_signal_default_risk_pct", 0.5)),
                    "manual_signal_ttl": int(getattr(request.app.state.settings, "manual_signal_ticket_ttl_minutes", 5)),
                    "manual_signal_symbols": list(getattr(request.app.state.settings, "effective_mt5_symbols", []) or []),
                }
            )
        if page_id == "paper-ledger":
            scope = context["current_principal"].scope
            from sqlalchemy import select as _select
            from app.models import StrategyConfig
            from app.services.paper_ledger import PaperLedgerService
            from app.services.tenancy import set_database_tenant

            ledger = getattr(request.app.state, "paper_ledger_service", None) or PaperLedgerService()
            try:
                paper_accounts = ledger.list_accounts(db, scope)
            except Exception:
                paper_accounts = []
            paper_configs: list[dict[str, Any]] = []
            try:
                set_database_tenant(db, scope.tenant_id)
                rows = db.scalars(
                    _select(StrategyConfig)
                    .where(
                        StrategyConfig.tenant_id == scope.tenant_id,
                        StrategyConfig.track == StrategyConfig.TRACK_USER_PAPER,
                    )
                    .order_by(StrategyConfig.id.asc())
                ).all()
                account_configs = {item["strategy_config_id"] for item in paper_accounts}
                paper_configs = [
                    {
                        "id": row.id,
                        "name": row.name,
                        "status": row.status,
                        "has_account": row.id in account_configs,
                    }
                    for row in rows
                ]
            except Exception:
                paper_configs = []
            from app.services.paper_share import PaperShareService

            try:
                share_link = PaperShareService().get_active(db, scope)
            except Exception:
                share_link = None
            context.update({"paper_accounts": paper_accounts, "paper_configs": paper_configs, "share_link": share_link})
        if page_id == "portfolio-risk":
            scope = context["current_principal"].scope
            from sqlalchemy import select as _select
            from app.models import AccountRiskLedger
            from app.services.tenancy import set_database_tenant

            rows = []
            try:
                set_database_tenant(db, scope.tenant_id)
                rows = db.scalars(
                    _select(AccountRiskLedger).where(AccountRiskLedger.tenant_id == scope.tenant_id)
                ).all()
            except Exception:
                rows = []
            daily_values: list[float] = []
            drawdown_values: list[float] = []
            for row in rows:
                try:
                    day_start = float(row.day_start_equity or 0)
                    current = float(row.current_equity or 0)
                    high = float(row.high_water_equity or 0)
                    if day_start > 0:
                        daily_values.append(max(0.0, (day_start - current) / day_start * 100))
                    if high > 0:
                        drawdown_values.append(max(0.0, (high - current) / high * 100))
                except Exception:
                    continue
            context["risk_usage"] = {
                "daily_loss_pct": max(daily_values) if daily_values else None,
                "drawdown_pct": max(drawdown_values) if drawdown_values else None,
                "accounts": len(rows),
            }
            try:
                from datetime import UTC, datetime, timedelta
                from sqlalchemy import select as sa_select
                from app.models import RiskHistorySnapshot

                since = (datetime.now(UTC) - timedelta(days=14)).date().isoformat()
                history_rows = db.scalars(
                    sa_select(RiskHistorySnapshot)
                    .where(
                        RiskHistorySnapshot.tenant_id == scope.tenant_id,
                        RiskHistorySnapshot.day_key >= since,
                    )
                    .order_by(RiskHistorySnapshot.day_key.asc(), RiskHistorySnapshot.id.asc())
                ).all()
                context["risk_history"] = [
                    {
                        "day": item.day_key,
                        "daily_loss_pct": round(float(item.daily_loss_pct or 0.0), 2),
                        "drawdown_pct": round(float(item.drawdown_pct or 0.0), 2),
                        "equity": round(float(item.equity or 0.0), 2),
                    }
                    for item in history_rows
                ]
            except Exception:
                context["risk_history"] = []
            from app.services.risk_correlation import measure_correlation

            exposure_symbols = [
                str(item.get("symbol"))
                for item in (context.get("portfolio_exposures") or [])
                if item.get("symbol")
            ]
            try:
                correlation = measure_correlation(db, exposure_symbols)
            except Exception:
                correlation = {
                    "symbols": exposure_symbols,
                    "values": {},
                    "observations": 0,
                    "min_observations": 20,
                    "interval": None,
                    "as_of": None,
                    "reason": "Correlation could not be measured from stored candles.",
                }
            context["correlation"] = correlation
            try:
                from app.services.risk_stress import build_stress_test

                context["stress"] = build_stress_test(db, scope.tenant_id, move_pct=-1.0)
            except Exception:
                context["stress"] = None
        if page_id == "alerts":
            scope = context["current_principal"].scope
            category = (request.query_params.get("category") or "").strip().lower()
            if category not in NOTICE_CATEGORIES:
                category = ""
            context.update(
                {
                    "alerts": list_notifications(db, scope, category=category or None),
                    "alert_category": category or None,
                    "notification_preferences": get_preferences(db, scope),
                    "alert_rules": alert_rule_service.list_rules(db, scope),
                }
            )
        if page_id == "signal-journals":
            scope = context["current_principal"].scope
            context.update(
                {
                    "signal_journals": trading_service.list_signal_journals(
                        db, limit=200, tenant_id=scope.tenant_id
                    ),
                }
            )
        if page_id == "members":
            scope = context["current_principal"].scope
            context.update(
                {
                    "members": list_members(db, scope)["members"],
                    "invites": list_invites(db, scope)["invites"],
                    "seats": list_members(db, scope)["seats"],
                }
            )
        if page_id == "administration":
            scope = context["current_principal"].scope
            tenant_runtime = getattr(request.app.state, "tenant_runtime", None)
            context["favorite_symbols"] = (
                tenant_runtime.get_favorite_symbols(db, scope) if tenant_runtime is not None else []
            )
            context["strategy_catalog_names"] = strategy_catalog_names()
            is_platform_admin = _platform_admin_visible(
                context.get("current_principal"), request.app.state.settings
            )
            context["intelligence_admin"] = is_platform_admin
            context["intelligence_sources"] = []
            context["intelligence_sources_as_of"] = None
            if is_platform_admin:
                try:
                    from datetime import UTC, datetime

                    from app.services.intelligence.sources import source_status

                    context["intelligence_sources"] = source_status(db)
                    context["intelligence_sources_as_of"] = datetime.now(UTC).isoformat()
                except Exception:
                    context["intelligence_sources"] = []
        if page_id == "market-intelligence":
            selected_symbol = (request.query_params.get("symbol") or "").strip()
            selected_timeframe = (request.query_params.get("timeframe") or "").strip().lower()
            symbols = context.get("dashboard_mt5_symbols") or []
            if selected_symbol and selected_symbol in symbols:
                context["dashboard_mt5_primary_symbol"] = selected_symbol
            selected_execution_symbols = context.get("selected_execution_symbols") or []
            if not selected_execution_symbols and hasattr(trading_service, "get_selected_execution_symbols"):
                selected_execution_symbols = trading_service.get_selected_execution_symbols() or []
            selected_execution_symbols = [
                str(item).strip() for item in selected_execution_symbols if str(item).strip()
            ]
            primary_symbol = str(context.get("dashboard_mt5_primary_symbol") or "").strip()
            context["mi_pair_upgrade_required"] = bool(primary_symbol) and bool(selected_execution_symbols) and primary_symbol not in selected_execution_symbols
            if selected_timeframe in STRATEGY_TIMEFRAMES:
                context["selected_chart_timeframe"] = selected_timeframe

            # The intelligence snapshot reads stored rows only. A missing
            # table or a failed read must never stop the chart page.
            from app.services.intelligence.dashboard import (
                SUPPORTED_CURRENCIES,
                apply_snapshot_filters,
                build_instrument_context,
                read_dashboard_filters,
            )

            filters = read_dashboard_filters(request.query_params)
            is_platform_admin = _platform_admin_visible(
                context.get("current_principal"), request.app.state.settings
            )
            intelligence_snapshot = None
            intelligence_instrument = None
            intelligence_sources: list[dict[str, Any]] = []
            try:
                from app.services.intelligence import MarketIntelligenceAggregator

                raw_snapshot = MarketIntelligenceAggregator.build(db)
                intelligence_snapshot = apply_snapshot_filters(
                    raw_snapshot,
                    currency=filters.get("currency") or None,
                    importance=filters.get("importance") or None,
                    event_window=filters.get("event_window"),
                    anomaly_severity=filters.get("anomaly_severity") or None,
                )
                intelligence_instrument = build_instrument_context(
                    intelligence_snapshot if intelligence_snapshot is not None else raw_snapshot,
                    context["dashboard_mt5_primary_symbol"],
                )
                if is_platform_admin:
                    from app.services.intelligence.sources import source_status

                    intelligence_sources = source_status(db)
            except Exception:
                intelligence_snapshot = None
                intelligence_instrument = None
                intelligence_sources = []
            intelligence_today = None
            if intelligence_snapshot:
                try:
                    cur = intelligence_snapshot.get("currencies") or {}
                    currencies = cur.get("currencies") or {}
                    ranked = sorted(
                        (
                            (code, item)
                            for code, item in currencies.items()
                            if isinstance(item, dict) and item.get("score") is not None
                        ),
                        key=lambda pair: float(pair[1].get("score") or 0),
                        reverse=True,
                    )
                    events = intelligence_snapshot.get("events") or {}
                    upcoming = events.get("upcoming") or []
                    anomalies = intelligence_snapshot.get("anomalies") or {}
                    anomaly_items = anomalies.get("items") or []
                    news = intelligence_snapshot.get("news") or {}
                    news_items = news.get("items") or []
                    intelligence_today = {
                        "next_event": upcoming[0] if upcoming else None,
                        "leader": ranked[0] if ranked else None,
                        "laggard": ranked[-1] if len(ranked) > 1 else None,
                        "top_anomaly": anomaly_items[0] if anomaly_items else None,
                        "fresh_news": news_items[0] if news_items else None,
                    }
                except Exception:
                    intelligence_today = None
            context.update(
                {
                    "intelligence_snapshot": intelligence_snapshot,
                    "intelligence_instrument": intelligence_instrument,
                    "intelligence_filters": filters,
                    "intelligence_currency_options": SUPPORTED_CURRENCIES,
                    "intelligence_is_admin": is_platform_admin,
                    "intelligence_sources": intelligence_sources,
                    "intelligence_today": intelligence_today,
                }
            )
        return templates.TemplateResponse(request=request, name=template_name, context=context)

    for path, (page_id, template_name) in pages.items():
        async def page(
            request: Request,
            _: None = Depends(operator_dependency),
            db: Session = Depends(database_dependency),
            trading_service: TradingService = Depends(trading_dependency),
            profile_service: Mt5ProfileService = Depends(profile_dependency),
            _page_id: str = page_id,
            _template_name: str = template_name,
        ) -> HTMLResponse:
            return await render_page(_page_id, _template_name, request, db, trading_service, profile_service)

        router.add_api_route(path, page, methods=["GET"], response_class=HTMLResponse, name=f"ui-{page_id}")

    @router.post("/api/mt5/profiles/{profile_id}/signal-settings")
    async def update_profile_signal_settings(
        profile_id: int,
        request: Request,
        principal: CurrentPrincipal = Depends(require_scoped_write("settings.write")),
        db: Session = Depends(database_dependency),
        profile_service: Mt5ProfileService = Depends(profile_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        scope = principal.scope
        return profile_service.update_signal_settings(
            db,
            profile_id,
            scope,
            signal_engine_key=payload.get("signal_engine_key"),
            strategy_execution_mode=payload.get("strategy_execution_mode"),
            single_strategy_name=payload.get("single_strategy_name"),
            confirmed=bool(payload.get("confirmed", False)),
        )

    @router.post("/api/mt5/profiles/{profile_id}/signal-settings/rollback")
    async def rollback_profile_signal_settings(
        profile_id: int,
        request: Request,
        principal: CurrentPrincipal = Depends(require_scoped_write("settings.write")),
        db: Session = Depends(database_dependency),
        profile_service: Mt5ProfileService = Depends(profile_dependency),
    ) -> dict[str, Any]:
        scope = principal.scope
        return profile_service.rollback_signal_settings(db, profile_id, scope)

    @router.get("/api/ui/summary")
    async def ui_summary(request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        return DashboardService.ui_context(db, request.app.state, request.state.principal.tenant_id)

    @router.get("/api/ui/workspaces/{workspace}")
    async def workspace_summary(workspace: str, request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        projection = DashboardService.ui_context(db, request.app.state, request.state.principal.tenant_id)
        mapping = {
            "command-center": ["command_center", "positions", "executions"],
            "market-intelligence": ["timeframe_hierarchy"],
            "strategies": ["strategies"],
            "portfolio-risk": ["portfolio_risk", "portfolio_exposures", "risk_decisions"],
            "positions-execution": ["positions", "executions"],
            "research-lab": ["experiments", "execution_cost_profiles"],
            "operations": ["operations_summary", "incidents", "alerts", "deployment_evidence", "restore_drills", "secret_rotations", "live_workers"],
            "administration": ["system_health"],
        }
        keys = mapping.get(workspace, [])
        payload: dict[str, Any] = {"workspace": workspace, "as_of": projection["system_health"]["as_of"]}
        totals: dict[str, int] = {}
        for key in keys:
            payload[key] = projection[key]
            if isinstance(payload[key], list):
                totals[key] = len(payload[key])
        payload["total"] = totals
        return payload

    @router.get("/ui/strategies/{strategy_id}", response_class=HTMLResponse, name="ui-strategy-detail")
    async def strategy_detail(strategy_id: str, request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency), trading_service: TradingService = Depends(trading_dependency), profile_service: Mt5ProfileService = Depends(profile_dependency)) -> HTMLResponse:
        context = await _page_context(request, db, trading_service, profile_service, "strategies")
        strategy = next((item for item in context["strategies"] if item["strategy_id"] == strategy_id), None)
        if strategy is None:
            raise HTTPException(status_code=404, detail="Strategy not found.")
        score = strategy["latest_scorecard"]
        measured_stages = {score.get("evaluation_stage")} if score.get("evaluation_stage") else set()
        required = {"VALIDATION", "PAPER_TRADING"}
        context.update({"strategy": strategy, "activation_ready": required.issubset(measured_stages) and score.get("improves_portfolio") is True, "missing_activation_evidence": sorted(required - measured_stages)})
        return templates.TemplateResponse(request=request, name="pages/strategy_detail.html", context=context)

    @router.get("/api/ui/journals/{dataset}")
    async def paged_journal(dataset: str, request: Request, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), q: str = Query("", max_length=100), _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> dict[str, Any]:
        projection = DashboardService.ui_context(db, request.app.state, request.state.principal.tenant_id)
        allowed = {"executions", "risk_decisions", "incidents", "alerts", "experiments"}
        if dataset not in allowed:
            raise HTTPException(status_code=404, detail="Unknown journal dataset.")
        items = projection[dataset]
        if q.strip():
            needle = q.casefold()
            items = [item for item in items if needle in json.dumps(item, default=str).casefold()]
        return {"schema_version": projection["schema_version"], "dataset": dataset, "total": len(items), "limit": limit, "offset": offset, "items": items[offset:offset + limit]}

    @router.get("/api/market/candles")
    async def market_candles(
        request: Request,
        symbol: str = Query(..., min_length=1, max_length=40),
        interval: str | None = Query(default=None, max_length=10),
        limit: int = Query(default=200, ge=1, le=500),
        provider_aware: bool = Query(default=False),
        _: None = Depends(operator_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        chosen_interval = (interval or "").strip().lower() or settings.effective_strategy_candle_interval
        cache_key = (symbol.strip(), chosen_interval, limit, provider_aware)
        cached = _candle_cache_get(request.app.state, cache_key)
        if cached is None:
            # The worker-written shared cache comes before a live provider
            # read, so a chart load needs no broker session in this process.
            cached = _shared_cache_candles(request, db, symbol.strip(), chosen_interval, limit)
            if cached is not None:
                _candle_cache_set(request.app.state, cache_key, cached)
        if cached is not None:
            candles = cached
        else:
            try:
                candles = await asyncio.wait_for(
                    trading_service.get_market_candles(
                        symbol.strip(), chosen_interval, limit,
                        provider_aware=provider_aware,
                    ),
                    timeout=8.0,
                )
                _candle_cache_set(request.app.state, cache_key, candles)
            except asyncio.TimeoutError:
                raise HTTPException(
                    status_code=504,
                    detail="Market data provider did not respond in time.",
                )
            except Exception as exc:
                raise HTTPException(
                    status_code=502,
                    detail=str(exc).strip() or "Could not fetch market candles.",
                )
        from app.services.indicators import chart_indicators, detect_fvg_zones

        return {
            "symbol": symbol.strip(),
            "interval": chosen_interval,
            "candles": candles,
            "overlays": {"fvg": detect_fvg_zones(candles or [])},
            "indicators": chart_indicators(candles or []),
        }

    @router.get("/api/market/candles-batch")
    async def market_candles_batch(
        request: Request,
        symbols: str = Query(..., min_length=1, max_length=10000),
        interval: str | None = Query(default=None, max_length=10),
        limit: int = Query(default=12, ge=1, le=100),
        provider_aware: bool = Query(default=False),
        _: None = Depends(operator_dependency),
        trading_service: TradingService = Depends(trading_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        chosen_interval = (interval or "").strip().lower() or settings.effective_strategy_candle_interval
        results: dict[str, list[dict[str, Any]]] = {}
        for symbol in [s.strip() for s in symbols.split(",") if s.strip()]:
            cache_key = (symbol, chosen_interval, limit, provider_aware)
            cached = _candle_cache_get(request.app.state, cache_key)
            if cached is None:
                cached = _shared_cache_candles(request, db, symbol, chosen_interval, limit)
                if cached is not None:
                    _candle_cache_set(request.app.state, cache_key, cached)
            if cached is not None:
                results[symbol] = cached
                continue
            try:
                candles = await asyncio.wait_for(
                    trading_service.get_market_candles(
                        symbol, chosen_interval, limit,
                        provider_aware=provider_aware,
                    ),
                    timeout=8.0,
                )
                _candle_cache_set(request.app.state, cache_key, candles)
                results[symbol] = candles
            except Exception:
                results[symbol] = []
        return {"interval": chosen_interval, "results": results}

    @router.get("/api/ui/export/{dataset}.csv")
    async def export_journal(dataset: str, request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)) -> Response:
        require_feature(db, request.state.principal.scope, "data.export")
        export_credit = cost_for("journal_export")
        require_credits(db, request.state.principal.scope, export_credit.bucket, export_credit.cost)
        projection = DashboardService.ui_context(db, request.app.state, request.state.principal.tenant_id)
        allowed = {"executions", "risk_decisions", "incidents", "alerts", "experiments"}
        if dataset not in allowed:
            raise HTTPException(status_code=404, detail="Unknown export dataset.")
        rows = projection[dataset]
        output = io.StringIO(newline="")
        fields = sorted({key for row in rows for key in row}) if rows else ["status"]
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            safe = {}
            for key in fields:
                value = row.get(key, "")
                cell = json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value if value is not None else "")
                safe[key] = "'" + cell if cell.startswith(("=", "+", "-", "@")) else cell
            writer.writerow(safe)
        consume_credits(db, request.state.principal.scope, export_credit.bucket, export_credit.cost, "journal_export")
        return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="beacon-{dataset}.csv"'})

    @router.get("/api/stream")
    async def stream(request: Request, _: None = Depends(operator_dependency), db: Session = Depends(database_dependency)):
        tenant_id = request.state.principal.tenant_id
        symbol = request.query_params.get("symbol") or ""
        if not symbol:
            symbols = list(getattr(request.app.state.settings, "effective_mt5_symbols", []) or [])
            symbol = str(symbols[0]) if symbols else ""

        async def events():
            while True:
                if await request.is_disconnected():
                    break
                try:
                    projection = DashboardService.ui_context(db, request.app.state, tenant_id)
                    payload = {
                        "system_status": projection["system_health"]["status"],
                        "open_positions": projection["portfolio_risk"]["open_managed_positions"],
                        "incidents": projection["operations_summary"]["open_incidents"],
                    }
                    yield "event: update\ndata: " + json.dumps(payload) + "\n\n"
                except Exception:
                    yield "event: heartbeat\ndata: {\"ok\": true}\n\n"
                if symbol:
                    try:
                        from sqlalchemy import select as sa_select
                        from app.models.intelligence import MarketCandleCache

                        row = db.scalar(
                            sa_select(MarketCandleCache)
                            .where(MarketCandleCache.symbol == symbol)
                            .order_by(MarketCandleCache.as_of.desc())
                            .limit(1)
                        )
                        price = None
                        if row is not None:
                            bars = json.loads(row.payload_json or "[]")
                            if bars and isinstance(bars[-1], (list, tuple)) and len(bars[-1]) >= 5:
                                price = float(bars[-1][4])
                        if price is not None:
                            yield "event: price\ndata: " + json.dumps({"symbol": symbol, "price": price, "as_of": row.as_of.isoformat() if row.as_of else None}) + "\n\n"
                    except Exception:
                        pass
                try:
                    inbox = list_notifications(db, request.state.principal.scope)
                    yield "event: notifications\ndata: " + json.dumps({"unread_count": inbox.get("unread_count", 0), "items": len(inbox.get("notifications", []))}) + "\n\n"
                except Exception:
                    pass
                await asyncio.sleep(5)

        return StreamingResponse(events(), media_type="text/event-stream")

    return router
