"""OpenAI-compatible AI client (plan item 20).

The client calls a chat-completions endpoint with server-side keys. It never
stores keys in logs or responses. A ``fetcher`` can be injected for tests.
"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

import httpx


class AIClientError(Exception):
    """Raised when the AI endpoint cannot be reached or returns an error."""


class AIClient:
    def __init__(
        self,
        api_key: str,
        model_id: str,
        api_url: str,
        timeout_seconds: float = 15.0,
        fetcher: Callable[[str, dict[str, str], dict[str, Any]], Awaitable[httpx.Response]] | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model_id = (model_id or "").strip()
        self.api_url = (api_url or "").strip()
        self.timeout_seconds = float(timeout_seconds or 15.0)
        self._fetcher = fetcher

    def is_configured(self) -> bool:
        return bool(self.api_key and self.model_id and self.api_url)

    async def chat(self, messages: list[dict[str, str]], *, temperature: float = 0.2, max_tokens: int = 256) -> str:
        if not self.is_configured():
            raise AIClientError("AI client is not configured (missing key, model, or url).")
        payload = {
            "model": self.model_id,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            if self._fetcher is not None:
                response = await self._fetcher(self.api_url, headers, payload)
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(self.api_url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:  # pragma: no cover - exercised in tests via fetcher
            raise AIClientError(f"AI request failed: {exc}") from exc
        choices = data.get("choices") or []
        if not choices:
            raise AIClientError("AI response had no choices.")
        content = (choices[0].get("message") or {}).get("content")
        if content is None:
            raise AIClientError("AI response had no content.")
        return str(content).strip()

    @staticmethod
    def redact(text: str, secret: str = "") -> str:
        if secret:
            text = text.replace(secret, "***")
        return text
