"""Optional intelligence context for a trading signal.

Intelligence stays off by default. A strategy config's ``intelligence_mode``
controls whether context is attached, and the context is informational only:
it never changes an action or a risk limit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

VALID_MODES = {"informational", "confirmation", "risk_modifier", "eligibility_filter"}


def resolve_intelligence_mode(settings: Any, strategy_config: Any = None) -> str | None:
    if not bool(getattr(settings, "intelligence_enabled", False)):
        return None
    mode = getattr(strategy_config, "intelligence_mode", None) if strategy_config is not None else None
    if mode is None:
        mode = getattr(settings, "intelligence_mode", None)
    text = str(mode or "").strip().lower()
    if not text or text == "off":
        return None
    if text not in VALID_MODES:
        return None
    return text


def build_signal_context(
    db: Any,
    settings: Any,
    *,
    mode: str | None = None,
    strategy_config: Any = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return intelligence context for a signal, or ``None`` when disabled."""
    if not bool(getattr(settings, "intelligence_enabled", False)):
        return None
    resolved = resolve_intelligence_mode(settings, strategy_config)
    if mode is not None:
        candidate = str(mode).strip().lower()
        if candidate and candidate != "off":
            resolved = candidate if candidate in VALID_MODES else resolved
    if resolved is None:
        return None

    stamp = now or datetime.now(UTC)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)

    try:
        from app.services.intelligence import MarketIntelligenceAggregator

        snapshot = MarketIntelligenceAggregator.build(db, now=stamp)
    except Exception:  # noqa: BLE001 - intelligence never breaks a signal
        return None

    currency_block = snapshot.get("currencies") or {}
    currencies = currency_block.get("currencies") if isinstance(currency_block.get("currencies"), dict) else None
    events = (snapshot.get("events") or {}).get("upcoming", [])
    anomalies = (snapshot.get("anomalies") or {}).get("items", [])

    return {
        "mode": resolved,
        "as_of": snapshot.get("as_of"),
        "stale": bool(snapshot.get("stale", False)),
        "regime": snapshot.get("regime"),
        "overall_confidence": snapshot.get("overall_confidence"),
        "currencies": currencies,
        "upcoming_events": events[:10],
        "anomalies": anomalies[:10],
        "risk_conditions": snapshot.get("risk_conditions"),
        "version": "phase5",
    }
