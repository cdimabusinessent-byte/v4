"""OpenAI-compatible AI client (plan item 20).

The client calls a chat-completions endpoint with server-side keys. It never
stores keys in logs or responses. A ``fetcher`` can be injected for tests.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx


class AIClientError(Exception):
    """Raised when the AI endpoint cannot be reached or returns an error."""


class AIUrlError(ValueError):
    """Raised when an AI endpoint URL is not a public http(s) address."""


def validate_ai_url(url: str, *, resolve: bool = False) -> str:
    """Allow only public http(s) URLs. Blocks SSRF targets.

    ``resolve`` also checks the DNS result. Use it right before a real
    network call. Without it, literal IP addresses and local names are
    still blocked at save time.
    """
    raw = (url or "").strip()
    if not raw:
        raise AIUrlError("AI URL is required.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise AIUrlError("AI URL must start with http:// or https://.")
    if parsed.username or parsed.password:
        raise AIUrlError("AI URL must not include a user name or password.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise AIUrlError("AI URL must include a host name.")
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local", ".internal")):
        raise AIUrlError("AI URL must point to a public address.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not literal.is_global:
            raise AIUrlError("AI URL must point to a public address.")
        return raw
    if resolve:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise AIUrlError("AI URL host could not be resolved.") from exc
        for info in infos:
            address = ipaddress.ip_address(info[4][0])
            if not address.is_global:
                raise AIUrlError("AI URL must point to a public address.")
    return raw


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
        try:
            validate_ai_url(self.api_url, resolve=self._fetcher is None)
        except AIUrlError as exc:
            raise AIClientError(str(exc)) from exc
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
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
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
