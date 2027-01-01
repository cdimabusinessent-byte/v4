"""Deterministic natural-language draft for a paper strategy config.

The draft is a suggestion only. It never saves a config and never places orders.
"""

from __future__ import annotations

import json
from typing import Any

from app.config import Settings
from app.domain.strategy.engine import normalize_strategy_parameters, strategy_catalog_names
from app.services.ai_client import AIClient, AIClientError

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


async def draft_paper_strategy_with_ai(text: str, settings: Settings) -> dict[str, Any]:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        raise ValueError("Describe the paper strategy first.")
    if len(cleaned) > 500:
        raise ValueError("Keep the description under 500 characters.")

    client = AIClient(
        api_key=getattr(settings, "ai_api_key", ""),
        model_id=getattr(settings, "ai_model_id", ""),
        api_url=getattr(settings, "ai_api_url", ""),
    )
    if not client.is_configured():
        raise ValueError("AI drafting is not configured.")

    catalog = strategy_catalog_names()
    prompt = (
        "Return only JSON with keys name, strategy_names, parameters. "
        f"strategy_names must be a subset of {catalog}. "
        f"Description: {cleaned}"
    )
    messages = [{"role": "user", "content": prompt}]
    reply = ""
    for _ in range(2):
        try:
            reply = await client.chat(messages, temperature=0.0, max_tokens=300)
        except AIClientError as exc:
            raise ValueError(str(exc)) from exc
        cleaned_reply = reply.strip()
        if cleaned_reply.startswith("```"):
            cleaned_reply = cleaned_reply.strip("`").strip()
            if cleaned_reply.lower().startswith("json"):
                cleaned_reply = cleaned_reply[4:].strip()
        try:
            data = json.loads(cleaned_reply)
            break
        except json.JSONDecodeError:
            if _ == 1:
                raise ValueError("AI draft did not return valid JSON.")
            messages.append({"role": "assistant", "content": reply})
            messages.append({"role": "user", "content": "Return only valid JSON."})
            continue
    else:
        raise ValueError("AI draft did not return valid JSON.")

    names = [str(item) for item in data.get("strategy_names", []) if str(item) in catalog]
    if not names:
        raise ValueError("AI draft did not name a catalog strategy.")
    parameters = data.get("parameters", {})
    if not isinstance(parameters, dict):
        parameters = {}
    normalize_strategy_parameters({names[0]: parameters.get(names[0], {})})
    name = str(data.get("name") or cleaned[:80]).strip(" .")
    if len(name) < 3:
        name = f"Paper {names[0]}"
    return {
        "validated": True,
        "saved": False,
        "name": name,
        "strategy_names": names,
        "parameters": parameters,
        "notice": "AI draft only. Review it, then save it explicitly as a paper strategy.",
    }
