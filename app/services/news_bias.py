"""News bias service (plan item 20, news part).

Calls the AI client to read a news snippet and return a bias score in [-1, +1]
for EURUSD. The score is cached and can be consumed by sentiment-bias.
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.config import Settings
from app.services.ai_client import AIClient, AIClientError


_PROMPT = (
    "You are a forex analyst. Read the following news headlines about the US "
    "dollar and euro economy. Reply with a single JSON object only, with keys "
    "\"bias\" (number from -1.0 to 1.0, where positive means USD strong / EUR "
    "weak) and \"tags\" (list of short strings). No other text.\n\nHEADLINES:\n{headlines}"
)


def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _parse_bias(text: str) -> tuple[float, list[str]]:
    try:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        payload = json.loads(match.group(0) if match else text)
        bias = float(payload.get("bias", 0.0))
        tags = [str(t) for t in (payload.get("tags") or [])]
        return _clamp(bias), tags
    except (ValueError, TypeError, json.JSONDecodeError, AttributeError):
        # Fall back to a signed number if present.
        m = re.search(r"-?\d+(?:\.\d+)?", text)
        if m:
            try:
                return _clamp(float(m.group(0)), -1.0, 1.0), []
            except ValueError:
                pass
        return 0.0, []


_CACHED_BIAS: dict[str, float | None] = {}
_CACHED_TAGS: dict[str, list[str]] = {}
_DEFAULT_TENANT = "local"


def _key(tenant_id: str | None) -> str:
    return tenant_id if tenant_id else _DEFAULT_TENANT


def get_cached_bias(tenant_id: str | None = None) -> float | None:
    return _CACHED_BIAS.get(_key(tenant_id))


def set_cached_bias(bias: float | None, tags: list[str] | None = None, tenant_id: str | None = None) -> None:
    key = _key(tenant_id)
    _CACHED_BIAS[key] = bias
    if tags is not None:
        _CACHED_TAGS[key] = list(tags)


def get_cached_tags(tenant_id: str | None = None) -> list[str]:
    return list(_CACHED_TAGS.get(_key(tenant_id), []))


class NewsBiasService:
    @classmethod
    def from_context(cls, settings, db=None, scope=None, headlines: str = ""):
        """Build a service, preferring tenant-stored (encrypted) credentials."""
        api_key = getattr(settings, "ai_api_key", "")
        model_id = getattr(settings, "ai_model_id", "")
        api_url = getattr(settings, "ai_api_url", "")
        if db is not None and scope is not None:
            try:
                from app.services.ai_credentials import AiCredentialService

                svc = AiCredentialService(settings)
                k, m, u, _ = svc.resolve(db, scope)
                if k:
                    api_key, model_id, api_url = k, m, u
            except Exception:
                pass
        from app.services.ai_client import AIClient

        client = AIClient(api_key=api_key, model_id=model_id, api_url=api_url, timeout_seconds=getattr(settings, "ai_http_timeout_seconds", 15.0))
        tenant_id = getattr(scope, "tenant_id", None) if scope is not None else None
        return cls(settings, client=client, headlines=headlines, tenant_id=tenant_id)
    def __init__(self, settings: Settings, client: AIClient | None = None, headlines: str = "", tenant_id: str | None = None) -> None:
        self.settings = settings
        self.client = client or AIClient(
            api_key=getattr(settings, "ai_api_key", ""),
            model_id=getattr(settings, "ai_model_id", ""),
            api_url=getattr(settings, "ai_api_url", ""),
            timeout_seconds=getattr(settings, "ai_http_timeout_seconds", 15.0),
        )
        self.headlines = headlines or "No headlines provided."
        self.tenant_id = tenant_id
        self._cached_bias: float | None = None
        self._cached_tags: list[str] = []
        self._last_error: str | None = None

    async def refresh(self) -> dict[str, Any]:
        if not self.client.is_configured():
            self._last_error = "AI client not configured."
            return {"bias": 0.0, "tags": [], "error": self._last_error, "called": False}
        try:
            text = await self.client.chat(
                [{"role": "user", "content": _PROMPT.format(headlines=self.headlines)}]
            )
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            return {"bias": 0.0, "tags": [], "error": self._last_error, "called": True}
        bias, tags = _parse_bias(text)
        self._cached_bias = bias
        self._cached_tags = tags
        set_cached_bias(bias, tags, tenant_id=self.tenant_id)
        self._last_error = None
        return {"bias": bias, "tags": tags, "error": None, "called": True}

    def current_bias(self) -> float | None:
        return self._cached_bias

    def current_tags(self) -> list[str]:
        return list(self._cached_tags)

    @property
    def last_error(self) -> str | None:
        return self._last_error
