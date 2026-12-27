"""OpenAI Audio API client for the Beacon AI companion (Phase G).

Speech-to-text and text-to-speech run on the Beacon server. The provider key
stays in server settings and never reaches the browser. Errors carry a short
safe message only; no key, prompt or audio bytes are logged or returned.
"""

from __future__ import annotations

import httpx

from app.config import Settings
from app.services.ai_client import AIUrlError, validate_ai_url

VOICE_ERROR_MESSAGE = "The speech service did not answer. Try again later."
NO_SPEECH_MESSAGE = "No speech was recognized. Try again."


class VoiceError(Exception):
    """Raised when the speech provider fails or returns unusable audio."""


class VoiceClient:
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def api_key(self) -> str:
        return str(self.settings.ai_companion_api_key or "").strip()

    def base_url(self) -> str:
        """Provider API base. Use the explicit voice URL, else derive it from
        the chat URL (for example ``.../v1/chat/completions`` -> ``.../v1``)."""
        explicit = str(getattr(self.settings, "ai_companion_voice_api_url", "") or "").strip().rstrip("/")
        if explicit:
            return explicit
        chat = str(self.settings.ai_companion_api_url or "").strip().rstrip("/")
        for suffix in ("/chat/completions", "/responses"):
            if chat.endswith(suffix):
                return chat[: -len(suffix)]
        return chat

    @property
    def stt_model(self) -> str:
        return str(getattr(self.settings, "ai_companion_voice_stt_model", "") or "").strip()

    @property
    def tts_model(self) -> str:
        return str(getattr(self.settings, "ai_companion_voice_tts_model", "") or "").strip()

    def is_configured(self) -> bool:
        return bool(self.api_key and self.base_url() and self.stt_model and self.tts_model)

    def _endpoint(self, path: str) -> str:
        base = self.base_url()
        if not base:
            raise VoiceError("Voice is not configured.")
        try:
            validate_ai_url(base, resolve=self._transport is None)
        except AIUrlError as exc:
            raise VoiceError("Voice provider URL is not valid.") from exc
        return base + path

    def _client(self) -> httpx.AsyncClient:
        timeout = float(getattr(self.settings, "ai_companion_voice_timeout_seconds", 30.0) or 30.0)
        kwargs: dict[str, object] = {
            "timeout": timeout,
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str = "voice.webm",
        content_type: str = "audio/webm",
    ) -> str:
        """Send one recorded clip to the provider and return its text."""
        if not self.is_configured():
            raise VoiceError("Voice is not configured.")
        url = self._endpoint("/audio/transcriptions")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        data = {"model": self.stt_model, "response_format": "json"}
        files = {"file": (filename, audio, content_type)}
        try:
            async with self._client() as client:
                response = await client.post(url, headers=headers, data=data, files=files)
            response.raise_for_status()
            payload = response.json()
        except VoiceError:
            raise
        except Exception as exc:
            raise VoiceError(VOICE_ERROR_MESSAGE) from exc
        text = str(payload.get("text") or "").strip() if isinstance(payload, dict) else ""
        if not text:
            raise VoiceError(NO_SPEECH_MESSAGE)
        return text

    async def speak(self, text: str, *, voice: str, speed: float) -> tuple[bytes, str]:
        """Convert text to MP3 audio through the provider."""
        if not self.is_configured():
            raise VoiceError("Voice is not configured.")
        url = self._endpoint("/audio/speech")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "model": self.tts_model,
            "input": text,
            "voice": voice,
            "speed": float(speed),
            "response_format": "mp3",
        }
        try:
            async with self._client() as client:
                response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            audio = response.content
        except VoiceError:
            raise
        except Exception as exc:
            raise VoiceError(VOICE_ERROR_MESSAGE) from exc
        if not audio:
            raise VoiceError(VOICE_ERROR_MESSAGE)
        content_type = str(response.headers.get("content-type") or "audio/mpeg").split(";")[0].strip() or "audio/mpeg"
        return audio, content_type
