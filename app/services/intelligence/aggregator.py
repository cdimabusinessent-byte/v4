"""Build one Market Intelligence snapshot from stored rows.

The aggregator reads only what the engine has already stored. It never calls
a provider, so a page or a tool can build it without network or broker access.
Every block carries its source, as_of and stale state. A missing block is
marked available=false with a reason instead of an empty value.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import (
    CurrencyStrengthSnapshot,
    EconomicEvent,
    IntelligenceSource,
    IntelligenceSourceHealth,
    MarketAnomaly,
    MarketNews,
)

STALE_AFTER = timedelta(minutes=15)


class MarketIntelligenceAggregator:
    """Read stored intelligence rows and return one JSON-safe snapshot."""

    @classmethod
    def build(cls, db: Session, *, now: datetime | None = None) -> dict[str, Any]:
        stamp = now or datetime.now(UTC)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)

        currency_block = cls._currency_block(db, stamp)
        event_block = cls._event_block(db, stamp)
        news_block = cls._news_block(db, stamp)
        anomaly_block = cls._anomaly_block(db, stamp)
        source_block = cls._source_block(db, stamp)

        stale_flags: list[str] = []
        if currency_block.get("stale"):
            stale_flags.append("currency_strength")
        if source_block.get("stale"):
            stale_flags.append("sources")
        if not event_block.get("available"):
            stale_flags.append("events")

        risk_conditions = {
            "available": True,
            "source": "economic_events",
            "as_of": stamp.isoformat(),
            "stale": bool(stale_flags),
            "event_windows": event_block.get("event_windows", []),
            "stale_flags": stale_flags,
        }

        overall_confidence = 0.0
        if currency_block.get("available"):
            try:
                overall_confidence = float(currency_block.get("confidence") or 0.0)
            except (TypeError, ValueError):
                overall_confidence = 0.0

        return {
            "as_of": stamp.isoformat(),
            "regime": "unknown",
            "overall_confidence": overall_confidence,
            "stale": bool(stale_flags),
            "currencies": currency_block,
            "events": event_block,
            "news": news_block,
            "anomalies": anomaly_block,
            "risk_conditions": risk_conditions,
            "sources": source_block,
        }

    @staticmethod
    def _stale(since: datetime | None, stamp: datetime) -> bool:
        if since is None:
            return True
        aware = since if since.tzinfo else since.replace(tzinfo=UTC)
        return stamp - aware > STALE_AFTER

    @classmethod
    def _currency_block(cls, db: Session, stamp: datetime) -> dict[str, Any]:
        row = db.scalar(
            select(CurrencyStrengthSnapshot).order_by(
                CurrencyStrengthSnapshot.as_of.desc(),
                CurrencyStrengthSnapshot.id.desc(),
            )
        )
        if row is None:
            return cls._missing("currency_strength_snapshots", stamp, "No strength snapshot stored.")
        try:
            payload = json.loads(row.payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        block = {
            "available": bool(payload.get("available", False)),
            "source": "currency_strength_snapshots",
            "as_of": (row.as_of or stamp).isoformat() if hasattr(row.as_of, "isoformat") else str(row.as_of),
            "stale": cls._stale(row.as_of, stamp),
            "reason": payload.get("reason"),
        }
        for key, value in payload.items():
            if key not in block:
                block[key] = value
        if not block["available"] and not block.get("reason"):
            block["reason"] = "Strength snapshot is not available."
        return block

    @staticmethod
    def _as_utc(value: Any) -> datetime | None:
        if value is None:
            return None
        if getattr(value, "tzinfo", None) is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @classmethod
    def _event_block(cls, db: Session, stamp: datetime) -> dict[str, Any]:
        stamp = cls._as_utc(stamp) or datetime.now(UTC)
        rows = db.scalars(
            select(EconomicEvent).order_by(EconomicEvent.scheduled_at.asc())
        ).all()
        upcoming_rows = [
            item for item in rows
            if cls._as_utc(item.scheduled_at) is not None
            and cls._as_utc(item.scheduled_at) >= stamp
        ][:20]
        recent_rows = [
            item for item in rows
            if cls._as_utc(item.scheduled_at) is not None
            and cls._as_utc(item.scheduled_at) < stamp
            and cls._as_utc(item.scheduled_at) >= stamp - timedelta(days=1)
        ][:20]
        recent_rows.sort(key=lambda item: cls._as_utc(item.scheduled_at), reverse=True)

        def row(item: EconomicEvent) -> dict[str, Any]:
            return {
                "id": item.id,
                "title": item.title,
                "currency": item.currency,
                "category": item.category,
                "importance": item.importance,
                "scheduled_at": item.scheduled_at.isoformat() if item.scheduled_at else None,
                "actual": item.actual,
                "forecast": item.forecast,
                "previous": item.previous,
                "status": item.status,
                "source_url": item.source_url,
            }

        windows: list[dict[str, Any]] = []
        for item in upcoming_rows:
            if item.importance not in {"high", "medium"}:
                continue
            start = item.scheduled_at - timedelta(minutes=60)
            end = item.scheduled_at + timedelta(minutes=60)
            windows.append(
                {
                    "currency": item.currency,
                    "event": item.title,
                    "starts_at": start.isoformat(),
                    "ends_at": end.isoformat(),
                }
            )

        available = bool(upcoming_rows or recent_rows)
        block = {
            "available": available,
            "source": "economic_events",
            "as_of": stamp.isoformat(),
            "stale": False,
            "upcoming": [row(item) for item in upcoming_rows],
            "recent": [row(item) for item in recent_rows],
            "event_windows": windows,
        }
        if not available:
            block["reason"] = "No economic events stored."
        return block

    @classmethod
    def _news_block(cls, db: Session, stamp: datetime) -> dict[str, Any]:
        rows = db.scalars(
            select(MarketNews).order_by(MarketNews.published_at.desc()).limit(20)
        ).all()
        if not rows:
            return cls._missing("market_news", stamp, "No market news stored.")

        sources = {
            source.id: source
            for source in db.scalars(select(IntelligenceSource)).all()
        }

        def row(item: MarketNews) -> dict[str, Any]:
            try:
                currencies = json.loads(item.currencies_json or "[]")
            except (TypeError, ValueError):
                currencies = []
            source = sources.get(item.source_id)
            return {
                "id": item.id,
                "title": item.title,
                "summary": item.summary,
                "url": item.url,
                "source_id": item.source_id,
                "source": source.name if source else None,
                "source_code": source.code if source else None,
                "published_at": item.published_at.isoformat() if item.published_at else None,
                "currencies": currencies,
                "category": item.category,
                "sentiment": item.sentiment,
                "importance": item.importance,
                "confidence": item.confidence,
            }

        return {
            "available": True,
            "source": "market_news",
            "as_of": stamp.isoformat(),
            "stale": False,
            "items": [row(item) for item in rows],
        }

    @classmethod
    def _anomaly_block(cls, db: Session, stamp: datetime) -> dict[str, Any]:
        rows = db.scalars(
            select(MarketAnomaly)
            .where(MarketAnomaly.resolved_at.is_(None))
            .where(MarketAnomaly.expires_at >= stamp)
            .order_by(MarketAnomaly.detected_at.desc())
            .limit(50)
        ).all()
        if not rows:
            return {
                "available": True,
                "source": "market_anomalies",
                "as_of": stamp.isoformat(),
                "stale": False,
                "items": [],
            }

        def row(item: MarketAnomaly) -> dict[str, Any]:
            try:
                measurements = json.loads(item.measurements_json or "{}")
            except (TypeError, ValueError):
                measurements = {}
            return {
                "id": item.id,
                "symbol": item.symbol,
                "timeframe": item.timeframe,
                "kind": item.kind,
                "severity": item.severity,
                "confidence": item.confidence,
                "detected_at": item.detected_at.isoformat() if item.detected_at else None,
                "expires_at": item.expires_at.isoformat() if item.expires_at else None,
                "measurements": measurements,
            }

        return {
            "available": True,
            "source": "market_anomalies",
            "as_of": stamp.isoformat(),
            "stale": False,
            "items": [row(item) for item in rows],
        }

    @classmethod
    def _source_block(cls, db: Session, stamp: datetime) -> dict[str, Any]:
        sources = db.scalars(select(IntelligenceSource).order_by(IntelligenceSource.code.asc())).all()
        if not sources:
            return cls._missing("intelligence_sources", stamp, "No intelligence sources registered.")

        latest_health: dict[int, IntelligenceSourceHealth] = {}
        for health in db.scalars(
            select(IntelligenceSourceHealth).order_by(IntelligenceSourceHealth.checked_at.desc())
        ).all():
            latest_health.setdefault(health.source_id, health)

        rows: list[dict[str, Any]] = []
        stale = False
        for source in sources:
            health = latest_health.get(source.id)
            row_stale = cls._stale(source.last_checked_at or (health.checked_at if health else None), stamp)
            if row_stale:
                stale = True
            rows.append(
                {
                    "code": source.code,
                    "name": source.name,
                    "kind": source.kind,
                    "enabled": source.enabled,
                    "terms_reviewed_at": source.terms_reviewed_at.isoformat() if source.terms_reviewed_at else None,
                    "last_checked_at": source.last_checked_at.isoformat() if source.last_checked_at else None,
                    "last_success_at": source.last_success_at.isoformat() if source.last_success_at else None,
                    "health": {
                        "ok": bool(health.ok) if health else None,
                        "checked_at": health.checked_at.isoformat() if health else None,
                        "http_status": health.http_status if health else None,
                        "items": health.items if health else None,
                        "error_code": health.error_code if health else None,
                    },
                    "stale": row_stale,
                }
            )

        return {
            "available": True,
            "source": "intelligence_sources",
            "as_of": stamp.isoformat(),
            "stale": stale,
            "items": rows,
        }

    @staticmethod
    def _missing(source: str, stamp: datetime, reason: str) -> dict[str, Any]:
        return {
            "available": False,
            "source": source,
            "as_of": stamp.isoformat(),
            "stale": True,
            "reason": reason,
        }
