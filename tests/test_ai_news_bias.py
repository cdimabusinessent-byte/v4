import asyncio

import httpx
import pytest

from app.config import Settings
from app.services.ai_client import AIClient
from app.services.news_bias import NewsBiasService, get_cached_bias, set_cached_bias


def test_ai_client_calls_endpoint_with_key():
    captured = {}

    async def fetcher(url, headers, payload):
        captured["url"] = url
        captured["headers"] = headers
        captured["payload"] = payload
        request = httpx.Request("POST", url)
        response = httpx.Response(200, json={"choices": [{"message": {"content": '{"bias": 0.7, "tags": ["strong-dollar"]}'}}]}, request=request)
        return response

    client = AIClient(api_key="secret-key", model_id="gpt-test", api_url="https://api.example.com/v1/chat/completions", fetcher=fetcher)
    assert client.is_configured()

    async def run():
        return await client.chat([{"role": "user", "content": "hi"}])

    text = asyncio.run(run())
    assert "bias" in text
    assert captured["headers"]["Authorization"] == "Bearer secret-key"
    assert captured["url"] == "https://api.example.com/v1/chat/completions"
    assert captured["payload"]["model"] == "gpt-test"


def test_news_bias_refresh_calls_ai_and_caches():
    set_cached_bias(None, [])

    async def fetcher(url, headers, payload):
        request = httpx.Request("POST", url)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"bias": -0.4, "tags": ["weak-dollar"]}'}}]}, request=request)

    settings = Settings(ai_news_bias_enabled=True, ai_api_key="k", ai_model_id="m", ai_api_url="https://x/y")
    service = NewsBiasService(settings, headlines="Dollar falls", client=AIClient("k", "m", "https://x/y", fetcher=fetcher))
    result = asyncio.run(service.refresh())
    assert result["called"] is True
    assert result["bias"] == -0.4
    assert result["tags"] == ["weak-dollar"]
    assert get_cached_bias() == -0.4


def test_news_bias_not_configured_does_not_call():
    settings = Settings(ai_news_bias_enabled=False)
    service = NewsBiasService(settings, headlines="x")
    assert not service.client.is_configured()
    result = asyncio.run(service.refresh())
    assert result["called"] is False
    assert result["error"] is not None
