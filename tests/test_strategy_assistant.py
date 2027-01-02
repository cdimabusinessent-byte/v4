"""Strategy assistant chat history, BYOK, daily limit and audit tests."""

from __future__ import annotations

import json
import os

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.main import create_app, get_db
from app.models import AppUser, Base, StrategyAssistantMessage, StrategyConfig, TenantAuditEvent, Trade
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode())
get_settings.cache_clear()

EMAIL = "strategy-assistant@example.com"
PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def signed_in_client(db: Session, monkeypatch, *, plan: str = "TRADER") -> tuple[TestClient, dict[str, str], str, int]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="assistant", device_name="test"),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    apply_plan(db, user.tenant_id, plan)
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    monkeypatch.setattr(app.state.settings, "strategy_assistant_daily_messages", 50)
    monkeypatch.setattr(app.state.settings, "strategy_assistant_rate_limit_per_minute", 100)
    monkeypatch.setattr(app.state.settings, "ai_api_key", "platform-key")
    monkeypatch.setattr(app.state.settings, "ai_model_id", "platform-model")
    monkeypatch.setattr(app.state.settings, "ai_api_url", "https://api.example.com/v1/chat/completions")
    login = app.state.mobile_auth_service.login_user(db, MobileAuthLoginRequest(email=EMAIL, password=PASSWORD))
    return client, {"Authorization": f"Bearer {login['session']['token']}"}, user.tenant_id, user.id


def close(client: TestClient, db: Session) -> None:
    client.__exit__(None, None, None)
    db.close()


def _chat(client: TestClient, headers: dict[str, str], text: str, conversation_id: int | None = None):
    body: dict[str, object] = {"text": text}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    return client.post("/api/strategy-assistant/messages", json=body, headers=headers)


def test_chat_history_is_saved_and_ai_never_creates_orders_or_configs(monkeypatch):
    seen_messages: list[list[dict[str, str]]] = []

    async def fake_chat(self, messages, *, temperature=0.2, max_tokens=256):
        seen_messages.append(messages)
        return json.dumps(
            {
                "reply": "Here is a paper draft for trend following.",
                "draft": {"name": "Quiet trend", "strategy_names": ["trend-following"], "parameters": {}},
            }
        )

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, tenant_id, _ = signed_in_client(db, monkeypatch)
    try:
        first = _chat(client, headers, "Draft a trend following strategy on EURUSD")
        assert first.status_code == 200, first.text
        payload = first.json()
        conversation_id = payload["conversation_id"]
        assert payload["message"]["role"] == "assistant"
        assert payload["draft"]["strategy_names"] == ["trend-following"]
        assert payload["draft"]["saved"] is False

        second = _chat(client, headers, "Make the entry more careful", conversation_id)
        assert second.status_code == 200, second.text
        # The second request sends the saved conversation history to the AI.
        assert len(seen_messages) == 2
        assert any(m["content"] == "Draft a trend following strategy on EURUSD" for m in seen_messages[1])

        detail = client.get(f"/api/strategy-assistant/conversations/{conversation_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        messages = detail.json()["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
        assert messages[0]["content"] == "Draft a trend following strategy on EURUSD"

        listed = client.get("/api/strategy-assistant/conversations", headers=headers)
        assert listed.status_code == 200
        assert [c["id"] for c in listed.json()["conversations"]] == [conversation_id]

        assert db.scalar(select(StrategyConfig).where(StrategyConfig.tenant_id == tenant_id)) is None
        assert db.scalar(select(Trade).where(Trade.tenant_id == tenant_id)) is None
        assert db.scalar(select(StrategyAssistantMessage).where(StrategyAssistantMessage.tenant_id == tenant_id)) is not None
    finally:
        close(client, db)


def test_byok_key_is_used_and_audit_written(monkeypatch):
    captured: list[str] = []

    async def fake_chat(self, messages, *, temperature=0.2, max_tokens=256):
        captured.append(self.api_key)
        return json.dumps({"reply": "BYOK reply", "draft": None})

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, tenant_id, _ = signed_in_client(db, monkeypatch)
    try:
        save = client.post(
            "/api/me/ai-credentials",
            json={
                "api_key": "tenant-secret-key",
                "model_id": "tenant-model",
                "api_url": "https://api.example.com/v1/chat/completions",
                "enabled": True,
            },
            headers=headers,
        )
        assert save.status_code == 200, save.text

        response = _chat(client, headers, "Explain breakout entries")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["byok_active"] is True
        assert captured == ["tenant-secret-key"]
        assert body["usage"]["byok_active"] is True
        assert body["message"]["model"] == "tenant-model"

        audit = db.scalar(
            select(TenantAuditEvent).where(
                TenantAuditEvent.tenant_id == tenant_id,
                TenantAuditEvent.action == "STRATEGY_ASSISTANT_MESSAGE",
            )
        )
        assert audit is not None
        assert audit.result == "SUCCESS"
        details = json.loads(audit.details_json)
        assert details["byok"] is True
        assert "tenant-secret-key" not in audit.details_json
    finally:
        close(client, db)


def test_daily_limit_returns_429(monkeypatch):
    async def fake_chat(self, messages, *, temperature=0.2, max_tokens=256):
        return json.dumps({"reply": "ok", "draft": None})

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, _, _ = signed_in_client(db, monkeypatch)
    try:
        monkeypatch.setattr(client.app.state.settings, "strategy_assistant_daily_messages", 1)
        first = _chat(client, headers, "First message")
        assert first.status_code == 200, first.text
        second = _chat(client, headers, "Second message")
        assert second.status_code == 429, second.text
        assert second.json()["code"] == "QUOTA_EXCEEDED"
        assert second.json()["metric"] == "strategy_assistant_messages_per_day"
    finally:
        close(client, db)


def test_rate_limit_returns_429(monkeypatch):
    async def fake_chat(self, messages, *, temperature=0.2, max_tokens=256):
        return json.dumps({"reply": "ok", "draft": None})

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, _, _ = signed_in_client(db, monkeypatch)
    try:
        monkeypatch.setattr(client.app.state.settings, "strategy_assistant_rate_limit_per_minute", 2)
        first = _chat(client, headers, "First message")
        assert first.status_code == 200, first.text
        second = _chat(client, headers, "Second message")
        assert second.status_code == 200, second.text
        third = _chat(client, headers, "Third message")
        assert third.status_code == 429, third.text
        assert third.headers.get("Retry-After")
    finally:
        close(client, db)


def test_archived_conversation_is_hidden(monkeypatch):
    async def fake_chat(self, messages, *, temperature=0.2, max_tokens=256):
        return json.dumps({"reply": "ok", "draft": None})

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, _, _ = signed_in_client(db, monkeypatch)
    try:
        sent = _chat(client, headers, "Hello")
        conversation_id = sent.json()["conversation_id"]
        deleted = client.delete(f"/api/strategy-assistant/conversations/{conversation_id}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        listed = client.get("/api/strategy-assistant/conversations", headers=headers)
        assert listed.json()["conversations"] == []
        missing = client.get(f"/api/strategy-assistant/conversations/{conversation_id}", headers=headers)
        assert missing.status_code == 404
    finally:
        close(client, db)
