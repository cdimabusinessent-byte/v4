"""Deterministic natural-language draft for a paper strategy config.

The draft is a suggestion only. It never saves a config and never places orders.
"""

from __future__ import annotations

from typing import Any

from app.domain.strategy.engine import normalize_strategy_parameters, strategy_catalog_names

ALIASES = {
    "trend following": "trend-following",
    "trend-following": "trend-following",
    "breakout": "breakout",
    "scalping": "scalping",
    "mean reversion": "mean-reversion",
    "mean-reversion": "mean-reversion",
    "momentum": "momentum",
    "smart money": "smart-money-concepts",
    "smart-money-concepts": "smart-money-concepts",
    "grid": "grid",
    "sentiment": "sentiment-bias",
    "sentiment-bias": "sentiment-bias",
    "pattern": "pattern-heuristic",
    "pattern-heuristic": "pattern-heuristic",
    "multi timeframe": "multi-timeframe-confluence",
    "multi-timeframe": "multi-timeframe-confluence",
    "pivot": "pivot-breakout",
    "pivot-breakout": "pivot-breakout",
    "rsi": "rsi-signal",
    "rsi-signal": "rsi-signal",
}


def draft_paper_strategy(text: str) -> dict[str, Any]:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        raise ValueError("Describe the paper strategy first.")
    if len(cleaned) > 500:
        raise ValueError("Keep the description under 500 characters.")
    lowered = cleaned.lower()
    catalog = strategy_catalog_names()
    picked: str | None = None
    for alias, name in ALIASES.items():
        if alias in lowered and name in catalog:
            picked = name
            break
    if picked is None:
        for name in catalog:
            if name.lower() in lowered:
                picked = name
                break
    if picked is None:
        raise ValueError("Name one catalog strategy, for example trend-following or breakout.")
    parameters: dict[str, Any] = {}
    normalize_strategy_parameters({picked: parameters})
    name = cleaned[:80].strip(" .") or picked
    if len(name) < 3:
        name = f"Paper {picked}"
    return {
        "validated": True,
        "saved": False,
        "name": name,
        "strategy_names": [picked],
        "parameters": parameters,
        "notice": "Draft only. Review it, then save it explicitly as a paper strategy.",
    }
