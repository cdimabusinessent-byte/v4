"""Data endpoints for the Market Intelligence Engine.

The professional-analysis endpoints stay in ``app.api.market_intelligence``.
This router serves stored intelligence data and the admin refresh pass. No
endpoint here trades, changes a risk limit, or waits on a provider. The
refresh and source controls are for platform administrators only.

The refresh pass gets its own database session from a session factory. It
never closes the session that the request itself uses.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_db,
    require_current_principal,
    require_platform_access,
    require_platform_write,
    require_scoped_write,
)
from app.services.bot_runtime import build_intelligence_candle_reader
from app.services.intelligence import MarketIntelligenceAggregator
from app.models.intelligence import IntelligenceUserPreference
from app.services.intelligence.dashboard import (
    apply_snapshot_filters,
    build_instrument_context,
    normalize_anomaly_severity,
    normalize_currency,
    normalize_event_window,
    normalize_importance,
)
from app.services.intelligence.sources import (
    SourceNotReviewedError,
    SourcePermissionRequiredError,
    set_source_enabled,
    source_status,
)


def _parse_review_date(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("terms_reviewed_at must be an ISO date or timestamp.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _match_symbol(item_symbol: str, wanted: str) -> bool:
    left = str(item_symbol or "").strip().upper()
    right = str(wanted or "").strip().upper()
    if not right:
        return True
    if left == right:
        return True
    from app.services.intelligence.currency_strength import parse_pair

    left_pair = parse_pair(left)
    right_pair = parse_pair(right)
    return left_pair is not None and left_pair == right_pair


def build_intelligence_router(
    *,
    session_factory: Callable[[], Any],
    refresh_runner: Callable[..., Any],
    database_dependency: Callable[..., Any] = get_db,
) -> APIRouter:
    router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

    @router.get("/snapshot")
    async def intelligence_snapshot(
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return MarketIntelligenceAggregator.build(db)

    @router.get("/currencies")
    async def intelligence_currencies(
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        snapshot = MarketIntelligenceAggregator.build(db)
        return snapshot.get("currencies") or {}

    @router.get("/events")
    async def intelligence_events(
        window: str = Query("all", max_length=20),
        currency: str | None = Query(None, max_length=8),
        importance: str | None = Query(None, max_length=20),
        limit: int = Query(20, ge=1, le=200),
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        snapshot = apply_snapshot_filters(
            MarketIntelligenceAggregator.build(db),
            currency=normalize_currency(currency),
            importance=normalize_importance(importance),
            event_window=normalize_event_window(window),
        )
        block = snapshot.get("events") or {}
        if isinstance(block, dict):
            for key in ("upcoming", "recent"):
                block[key] = list(block.get(key) or [])[:limit]
        return block

    @router.get("/news")
    async def intelligence_news(
        currency: str | None = Query(None, max_length=8),
        category: str | None = Query(None, max_length=40),
        source: str | None = Query(None, max_length=80),
        importance: str | None = Query(None, max_length=20),
        limit: int = Query(20, ge=1, le=200),
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        snapshot = apply_snapshot_filters(
            MarketIntelligenceAggregator.build(db),
            currency=normalize_currency(currency),
            importance=normalize_importance(importance),
        )
        block = snapshot.get("news") or {}
        if isinstance(block, dict):
            items = list(block.get("items") or [])
            wanted_category = str(category or "").strip().lower()
            wanted_source = str(source or "").strip().lower()
            if wanted_category:
                items = [item for item in items if str(item.get("category") or "").lower() == wanted_category]
            if wanted_source:
                items = [
                    item
                    for item in items
                    if str(item.get("source_code") or "").lower() == wanted_source
                    or str(item.get("source_id") or "") == wanted_source
                ]
            block["items"] = items[:limit]
        return block

    @router.get("/anomalies")
    async def intelligence_anomalies(
        symbol: str | None = Query(None, max_length=40),
        severity: str | None = Query(None, max_length=20),
        kind: str | None = Query(None, max_length=40),
        limit: int = Query(50, ge=1, le=200),
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        snapshot = apply_snapshot_filters(
            MarketIntelligenceAggregator.build(db),
            anomaly_severity=normalize_anomaly_severity(severity),
        )
        block = snapshot.get("anomalies") or {}
        if isinstance(block, dict):
            items = list(block.get("items") or [])
            if symbol:
                items = [item for item in items if _match_symbol(str(item.get("symbol") or ""), symbol)]
            wanted_kind = str(kind or "").strip().lower()
            if wanted_kind:
                items = [item for item in items if str(item.get("kind") or "").lower() == wanted_kind]
            block["items"] = items[:limit]
        return block

    @router.get("/instrument/{symbol}")
    async def intelligence_instrument(
        symbol: str,
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        snapshot = MarketIntelligenceAggregator.build(db)
        return build_instrument_context(snapshot, symbol)

    @router.get("/sources")
    async def intelligence_sources(
        _platform_scope: Any = Depends(require_platform_access),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {
            "available": True,
            "source": "intelligence_sources",
            "as_of": datetime.now(UTC).isoformat(),
            "items": source_status(db),
        }

    @router.patch("/sources/{code}")
    @router.post("/sources/{code}")
    async def update_intelligence_source(
        code: str,
        request: Request,
        _platform_scope: Any = Depends(require_platform_write),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="A JSON object is required.")
        try:
            reviewed_at = _parse_review_date(payload.get("terms_reviewed_at", payload.get("reviewed_at")))
            permission_at = _parse_review_date(
                payload.get(
                    "automated_access_permission_at",
                    payload.get(
                        "permission_recorded_at",
                        payload.get("written_permission_at", payload.get("permission_at")),
                    ),
                )
            )
            poll_seconds = payload.get("poll_seconds")
            if poll_seconds is not None:
                poll_seconds = int(poll_seconds)
            source = set_source_enabled(
                db,
                code,
                bool(payload.get("enabled", False)),
                reviewed_at=reviewed_at,
                terms_note=payload.get("terms_note"),
                poll_seconds=poll_seconds,
                automated_access_permission_at=permission_at,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SourceNotReviewedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except SourcePermissionRequiredError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        status = next((item for item in source_status(db) if item["code"] == source.code), None)
        return {
            "available": True,
            "source": "intelligence_sources",
            "as_of": datetime.now(UTC).isoformat(),
            "item": status,
        }

    @router.post("/refresh")
    async def refresh_intelligence(
        request: Request,
        _platform_scope: Any = Depends(require_platform_write),
    ) -> dict[str, Any]:
        """Run one collection pass now. Returns the same counts as the loop."""
        settings = request.app.state.settings
        result = await refresh_runner(
            settings,
            session_factory,
            read_candles=build_intelligence_candle_reader(request.app),
        )
        return {"refresh": result}

    @router.get("/preferences")
    async def get_preferences(
        request: Request,
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        scope = request.state.principal.scope
        pref = db.scalar(
            select(IntelligenceUserPreference).where(
                IntelligenceUserPreference.tenant_id == scope.tenant_id
            )
        )
        if pref is None:
            pref = IntelligenceUserPreference(tenant_id=scope.tenant_id)
            db.add(pref)
            db.commit()
            db.refresh(pref)
        return {
            "notify_events": bool(pref.notify_events),
            "notify_anomalies": bool(pref.notify_anomalies),
            "min_importance": pref.min_importance,
            "reminder_lead_minutes": int(pref.reminder_lead_minutes or 60),
        }

    @router.post("/preferences")
    async def set_preferences(
        request: Request,
        _principal: Any = Depends(require_current_principal),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        from pydantic import BaseModel

        payload = await request.json()
        scope = request.state.principal.scope
        pref = db.scalar(
            select(IntelligenceUserPreference).where(
                IntelligenceUserPreference.tenant_id == scope.tenant_id
            )
        )
        if pref is None:
            pref = IntelligenceUserPreference(tenant_id=scope.tenant_id)
            db.add(pref)
        if "notify_events" in payload:
            pref.notify_events = bool(payload.get("notify_events"))
        if "notify_anomalies" in payload:
            pref.notify_anomalies = bool(payload.get("notify_anomalies"))
        if "min_importance" in payload:
            pref.min_importance = str(payload.get("min_importance") or "high")
        if "reminder_lead_minutes" in payload:
            try:
                pref.reminder_lead_minutes = max(1, int(payload.get("reminder_lead_minutes")))
            except (TypeError, ValueError):
                pass
        db.add(pref)
        db.commit()
        db.refresh(pref)
        return {
            "notify_events": bool(pref.notify_events),
            "notify_anomalies": bool(pref.notify_anomalies),
            "min_importance": pref.min_importance,
            "reminder_lead_minutes": int(pref.reminder_lead_minutes or 60),
        }

    return router
