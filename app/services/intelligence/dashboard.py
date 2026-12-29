"""View helpers for the Market Intelligence dashboard and data endpoints.

The helpers work only on the JSON-safe snapshot from the aggregator. They never
touch the database or a provider, so every page and endpoint shows stored rows
only.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from .currency_strength import CURRENCIES, parse_pair

IMPORTANCE_VALUES = ("critical", "high", "medium", "low", "unknown")
EVENT_WINDOWS = ("all", "upcoming", "released")
ANOMALY_SEVERITIES = ("critical", "high", "medium", "low")
SUPPORTED_CURRENCIES = tuple(CURRENCIES)


def normalize_currency(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    return text if text in CURRENCIES else None


def normalize_importance(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in IMPORTANCE_VALUES else None


def normalize_event_window(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {"released", "recent"}:
        return "released"
    if text == "upcoming":
        return "upcoming"
    return "all"


def normalize_anomaly_severity(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in ANOMALY_SEVERITIES else None


def read_dashboard_filters(params: Mapping[str, Any]) -> dict[str, str]:
    return {
        "currency": normalize_currency(params.get("currency")) or "",
        "importance": normalize_importance(params.get("importance")) or "",
        "event_window": normalize_event_window(params.get("event_window")),
        "anomaly_severity": normalize_anomaly_severity(params.get("anomaly_severity")) or "",
    }


def _event_matches(item: Mapping[str, Any], currency: str | None, importance: str | None) -> bool:
    if currency and str(item.get("currency") or "").upper() != currency:
        return False
    if importance and str(item.get("importance") or "").lower() != importance:
        return False
    return True


def _news_matches(item: Mapping[str, Any], currency: str | None, importance: str | None) -> bool:
    if currency:
        currencies = [str(code).upper() for code in (item.get("currencies") or [])]
        if currency not in currencies:
            return False
    if importance and str(item.get("importance") or "").lower() != importance:
        return False
    return True


def _anomaly_matches(item: Mapping[str, Any], currency: str | None, severity: str | None) -> bool:
    if currency and currency not in str(item.get("symbol") or "").upper():
        return False
    if severity and str(item.get("severity") or "").lower() != severity:
        return False
    return True


def apply_snapshot_filters(
    snapshot: Mapping[str, Any],
    *,
    currency: str | None = None,
    importance: str | None = None,
    event_window: str | None = None,
    anomaly_severity: str | None = None,
) -> dict[str, Any]:
    """Return a copy of the snapshot with the dashboard filters applied."""
    result = deepcopy(dict(snapshot))
    currency = normalize_currency(currency)
    importance = normalize_importance(importance)
    window = normalize_event_window(event_window)
    anomaly_severity = normalize_anomaly_severity(anomaly_severity)

    events = result.get("events")
    if isinstance(events, dict):
        for key in ("upcoming", "recent"):
            items = events.get(key) or []
            events[key] = [
                item for item in items if isinstance(item, Mapping) and _event_matches(item, currency, importance)
            ]
        if window == "upcoming":
            events["recent"] = []
        elif window == "released":
            events["upcoming"] = []
        windows = events.get("event_windows") or []
        if currency:
            windows = [item for item in windows if str(item.get("currency") or "").upper() == currency]
        events["event_windows"] = windows

    news = result.get("news")
    if isinstance(news, dict):
        items = news.get("items") or []
        news["items"] = [
            item for item in items if isinstance(item, Mapping) and _news_matches(item, currency, importance)
        ]

    anomalies = result.get("anomalies")
    if isinstance(anomalies, dict):
        items = anomalies.get("items") or []
        anomalies["items"] = [
            item for item in items if isinstance(item, Mapping) and _anomaly_matches(item, currency, anomaly_severity)
        ]

    result["filters"] = {
        "currency": currency,
        "importance": importance,
        "event_window": window,
        "anomaly_severity": anomaly_severity,
    }
    return result


def _same_instrument(left: str, right: str) -> bool:
    left_text = str(left or "").strip().upper()
    right_text = str(right or "").strip().upper()
    if not left_text or not right_text:
        return False
    if left_text == right_text:
        return True
    left_pair = parse_pair(left_text)
    right_pair = parse_pair(right_text)
    return left_pair is not None and left_pair == right_pair


def _missing(source: str, as_of: Any, reason: str, *, stale: bool = True) -> dict[str, Any]:
    return {
        "available": False,
        "source": source,
        "as_of": as_of,
        "stale": stale,
        "reason": reason,
    }


def build_instrument_context(snapshot: Mapping[str, Any], symbol: str) -> dict[str, Any]:
    """Build the instrument panel from one stored snapshot."""
    text = str(symbol or "").strip().upper()
    pair = parse_pair(text)
    codes = [pair[0], pair[1]] if pair is not None else []

    currency_block = snapshot.get("currencies") if isinstance(snapshot.get("currencies"), Mapping) else {}
    all_strength = currency_block.get("currencies") if isinstance(currency_block.get("currencies"), Mapping) else {}
    strength = {code: all_strength[code] for code in codes if code in all_strength}
    missing_currencies = [code for code in codes if code not in all_strength]
    if currency_block.get("available") and codes and strength:
        fundamental = {
            "available": True,
            "source": currency_block.get("source") or "currency_strength_snapshots",
            "as_of": currency_block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(currency_block.get("stale", True)),
            "reason": None,
            "currencies": strength,
            "missing_currencies": missing_currencies,
        }
    else:
        fallback_reason = (
            "No strength data for this instrument."
            if codes
            else "No stored intelligence for this instrument."
        )
        fundamental = _missing(
            str(currency_block.get("source") or "currency_strength_snapshots"),
            currency_block.get("as_of") or snapshot.get("as_of"),
            str(currency_block.get("reason") or fallback_reason),
            stale=bool(currency_block.get("stale", True)),
        )
        fundamental["currencies"] = {}
        fundamental["missing_currencies"] = codes

    event_block = snapshot.get("events") if isinstance(snapshot.get("events"), Mapping) else {}

    def relevant_event(item: Mapping[str, Any]) -> bool:
        return bool(codes) and str(item.get("currency") or "").upper() in codes

    upcoming = [item for item in (event_block.get("upcoming") or []) if isinstance(item, Mapping) and relevant_event(item)]
    recent = [item for item in (event_block.get("recent") or []) if isinstance(item, Mapping) and relevant_event(item)]
    if event_block.get("available"):
        events = {
            "available": True,
            "source": event_block.get("source") or "economic_events",
            "as_of": event_block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(event_block.get("stale", False)),
            "reason": None,
            "upcoming": upcoming,
            "recent": recent,
        }
    else:
        events = _missing(
            str(event_block.get("source") or "economic_events"),
            event_block.get("as_of") or snapshot.get("as_of"),
            str(event_block.get("reason") or "No economic events stored."),
            stale=bool(event_block.get("stale", True)),
        )
        events["upcoming"] = []
        events["recent"] = []

    news_block = snapshot.get("news") if isinstance(snapshot.get("news"), Mapping) else {}
    news_items = [
        item
        for item in (news_block.get("items") or [])
        if isinstance(item, Mapping)
        and bool(codes)
        and any(str(code).upper() in codes for code in (item.get("currencies") or []))
    ]
    if news_block.get("available"):
        news = {
            "available": True,
            "source": news_block.get("source") or "market_news",
            "as_of": news_block.get("as_of") or snapshot.get("as_of"),
            "stale": bool(news_block.get("stale", False)),
            "reason": None,
            "items": news_items,
        }
    else:
        news = _missing(
            str(news_block.get("source") or "market_news"),
            news_block.get("as_of") or snapshot.get("as_of"),
            str(news_block.get("reason") or "No market news stored."),
            stale=bool(news_block.get("stale", True)),
        )
        news["items"] = []

    anomaly_block = snapshot.get("anomalies") if isinstance(snapshot.get("anomalies"), Mapping) else {}
    anomaly_items = [
        item
        for item in (anomaly_block.get("items") or [])
        if isinstance(item, Mapping) and _same_instrument(str(item.get("symbol") or ""), text)
    ]
    anomalies = {
        "available": bool(anomaly_block.get("available", False)),
        "source": anomaly_block.get("source") or "market_anomalies",
        "as_of": anomaly_block.get("as_of") or snapshot.get("as_of"),
        "stale": bool(anomaly_block.get("stale", False)),
        "reason": anomaly_block.get("reason"),
        "items": anomaly_items,
    }
    if not anomalies["available"]:
        anomalies["reason"] = anomalies["reason"] or "No anomalies are available."

    risk_conditions = snapshot.get("risk_conditions") if isinstance(snapshot.get("risk_conditions"), Mapping) else {}
    has_context = bool(
        fundamental.get("available")
        or (events.get("available") and (upcoming or recent))
        or (news.get("available") and news_items)
        or anomaly_items
    )
    signal_context = {
        "available": has_context,
        "source": "market_intelligence",
        "as_of": snapshot.get("as_of"),
        "stale": bool(snapshot.get("stale", True)),
        "reason": None if has_context else "No stored intelligence for this instrument.",
        "regime": snapshot.get("regime"),
        "overall_confidence": snapshot.get("overall_confidence"),
        "risk_conditions": risk_conditions,
    }

    content = {
        "symbol": text,
        "base": pair[0] if pair else None,
        "quote": pair[1] if pair else None,
        "currencies": codes,
        "source": "market_intelligence",
        "as_of": snapshot.get("as_of"),
        "stale": bool(snapshot.get("stale", True)),
        "fundamental": fundamental,
        "events": events,
        "news": news,
        "anomalies": anomalies,
        "signal_context": signal_context,
    }
    if not has_context:
        content["available"] = False
        content["reason"] = "No stored intelligence for this instrument."
    else:
        content["available"] = True
        content["reason"] = None
    return content


__all__ = [
    "ANOMALY_SEVERITIES",
    "EVENT_WINDOWS",
    "IMPORTANCE_VALUES",
    "SUPPORTED_CURRENCIES",
    "apply_snapshot_filters",
    "build_instrument_context",
    "normalize_anomaly_severity",
    "normalize_currency",
    "normalize_event_window",
    "normalize_importance",
    "read_dashboard_filters",
]
