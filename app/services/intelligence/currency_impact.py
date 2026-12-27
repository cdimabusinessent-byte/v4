"""Transparent currency impact score for the Market Intelligence Engine.

The formula from the plan:

    impact = importance_weight
           * surprise_factor
           * source_reliability
           * currency_relevance
           * market_confirmation

Every factor is in ``[0, 1]`` and stored with the result, so an answer can
explain the number. A missing factor makes the score ``None``; it never becomes
zero and it never becomes "neutral".

A positive score is a size, not a direction. Direction is a separate field, and
a rate rise above expectation can be bearish for that currency.
"""

from __future__ import annotations

from typing import Any

IMPORTANCE_WEIGHTS: dict[str, float] = {
    "low": 0.25,
    "medium": 0.5,
    "high": 0.8,
    "critical": 1.0,
}

# Official publishers first. An unknown source gets the cautious default.
SOURCE_RELIABILITY: dict[str, float] = {
    "federal_reserve": 1.0,
    "ecb": 1.0,
    "bank_of_england": 1.0,
    "bank_of_japan": 1.0,
    "snb": 1.0,
    "bank_of_canada": 1.0,
    "rba": 1.0,
    "rbnz": 1.0,
    "us_bls": 0.95,
    "us_bea": 0.95,
    "us_census": 0.95,
    "eurostat": 0.95,
    "uk_ons": 0.95,
    "manual": 0.7,
}
DEFAULT_SOURCE_RELIABILITY = 0.6

# Surprise scale: a 10% beat against forecast is a full-strength surprise.
SURPRISE_SCALE = 0.10


def importance_weight(importance: str | None) -> float | None:
    """Map a stored importance label to its weight."""
    if not importance:
        return None
    return IMPORTANCE_WEIGHTS.get(str(importance).strip().lower())


def source_reliability(source_code: str | None) -> float:
    return SOURCE_RELIABILITY.get(str(source_code or "").strip().lower(), DEFAULT_SOURCE_RELIABILITY)


def surprise(actual: float | None, forecast: float | None) -> float | None:
    """Raw ``actual - forecast``. ``None`` when either value is missing."""
    if actual is None or forecast is None:
        return None
    return round(float(actual) - float(forecast), 6)


def surprise_factor(actual: float | None, forecast: float | None) -> float | None:
    """Scale the surprise into ``[0, 1]``. Sign is kept in a separate field."""
    if actual is None or forecast is None:
        return None
    scale = max(abs(float(forecast)), 1e-9)
    return round(min(1.0, abs(float(actual) - float(forecast)) / (scale * SURPRISE_SCALE)), 4)


def surprise_sign(actual: float | None, forecast: float | None) -> str:
    """``above``, ``below``, ``inline`` or ``unavailable``."""
    value = surprise(actual, forecast)
    if value is None:
        return "unavailable"
    if abs(value) < 1e-12:
        return "inline"
    return "above" if value > 0 else "below"


def clamp(value: float | None) -> float | None:
    if value is None:
        return None
    return round(max(0.0, min(1.0, float(value))), 4)


def impact_score(
    *,
    importance: str | None,
    actual: float | None,
    forecast: float | None,
    source_code: str | None,
    currency_relevance: float | None = 1.0,
    market_confirmation: float | None = None,
    category: str = "",
) -> dict[str, Any]:
    """Build the score and every factor behind it.

    ``market_confirmation`` is optional. When it is absent the score is
    ``None`` unless ``allow_missing_confirmation`` is used through
    ``market_confirmation=1.0`` by the caller. The default keeps the honest
    answer: an unconfirmed event has no implied score yet.
    """
    weight = importance_weight(importance)
    surprise_value = surprise(actual, forecast)
    factor = surprise_factor(actual, forecast)
    relevance = clamp(currency_relevance)
    confirmation = clamp(market_confirmation)
    reliability = source_reliability(source_code)

    factors = {
        "importance_weight": weight,
        "surprise_factor": factor,
        "source_reliability": reliability,
        "currency_relevance": relevance,
        "market_confirmation": confirmation,
    }
    missing = [name for name, value in factors.items() if value is None]
    score: float | None = None
    if not missing:
        product = 1.0
        for value in factors.values():
            product *= float(value)  # type: ignore[arg-type]
        score = round(max(0.0, min(1.0, product)), 4)

    return {
        "score": score,
        "factors": factors,
        "missing_factors": missing,
        "surprise": surprise_value,
        "surprise_sign": surprise_sign(actual, forecast),
        "category": category,
        "direction": "unavailable",
        "direction_note": (
            "Direction is not part of the score. Read the surprise sign with the category: "
            "a higher-than-expected rate can be bearish for that currency."
        ),
    }


__all__ = [
    "DEFAULT_SOURCE_RELIABILITY",
    "IMPORTANCE_WEIGHTS",
    "SOURCE_RELIABILITY",
    "SURPRISE_SCALE",
    "impact_score",
    "importance_weight",
    "source_reliability",
    "surprise",
    "surprise_factor",
    "surprise_sign",
]
