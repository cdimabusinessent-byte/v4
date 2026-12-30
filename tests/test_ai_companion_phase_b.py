"""Phase B tests for the AI companion page and message route.

Covers: signed-out redirect, the unlocked companion page on PAPER and TRADER,
message persistence with history, the monthly quota (429) and tenant isolation.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantEntitlement, UsageCounter
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_client import AIClient, AIResponse
from app.services.auth import MobileAuthService
from app.services.plans import PLAN_CATALOG, apply_plan

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
EMAIL_A = "companion-a@example.com"
EMAIL_B = "companion-b@example.com"
QUOTA = 3000


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def set_plan(db: Session, tenant_id: str, plan: str) -> None:
    apply_plan(db, tenant_id, plan)
    db.commit()


def lock_companion(db: Session, tenant_id: str) -> None:
    row = db.get(TenantEntitlement, tenant_id)
    assert row is not None
    row.features_json = json.dumps(["exec.paper"])
    db.add(row)
    db.commit()


def headers_for(app, db: Session, email: str) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


def enable_companion(app) -> None:
    settings = app.state.settings
    settings.ai_companion_enabled = True
    settings.ai_companion_model = MODEL
    settings.ai_companion_api_url = "https://api.example.com/v1/chat/completions"
    settings.ai_companion_api_key = "test-key"


def fake_answer(monkeypatch) -> None:
    async def respond(self, messages, **kwargs):
        return AIResponse(text="Your stored equity is 1180.", model=MODEL, tokens_in=3, tokens_out=4)

    monkeypatch.setattr(AIClient, "respond", respond)


def test_companion_page_requires_a_session() -> None:
    app = create_app()
    with TestClient(app) as client:
        response = client.get("/ui/companion")
    assert response.status_code == 401


def test_paper_plan_sees_the_chat_form() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        page = client.get("/ui/companion", headers=headers)
    assert page.status_code == 200, page.text
    assert "companion-form" in page.text
    assert "locked-panel" not in page.text
    assert tenant_id


def test_trader_plan_sees_the_chat_form() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        page = client.get("/ui/companion", headers=headers)
    assert page.status_code == 200, page.text
    assert "companion-form" in page.text
    assert "Beacon AI" in page.text
    assert "companion.js" in page.text


def test_message_is_stored_and_history_is_returned(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        sent = client.post(
            "/api/companion/messages",
            json={"message": "How much do I have?", "mode": "advice"},
            headers=headers,
        )
        assert sent.status_code == 200, sent.text
        body = sent.json()
        conversation_id = body["conversation_id"]
        assert body["answer"] == "Your stored equity is 1180."

        conversations = client.get("/api/companion/conversations", headers=headers)
        assert conversations.status_code == 200, conversations.text
        assert [row["id"] for row in conversations.json()["conversations"]] == [conversation_id]

        history = client.get(f"/api/companion/conversations/{conversation_id}", headers=headers)
        assert history.status_code == 200, history.text
        assert [row["role"] for row in history.json()["messages"]] == ["user", "assistant"]

        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        assert usage.json()["messages_today"] == 1
        assert usage.json()["tokens_in_month"] == 3


def test_paper_plan_can_send_a_message(monkeypatch) -> None:
    db = make_db()
    register(db, EMAIL_A)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
        assert response.status_code == 200, response.text
        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        body = usage.json()
        assert body["plan"] == "PAPER"
        assert body["messages_today"] == 1
        assert body["messages_per_month"] == PLAN_CATALOG["PAPER"].limits["ai_messages_per_month"]


def test_quota_refuses_the_message_before_the_ai_call(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    now = datetime.now(UTC)
    period_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    db.add(
        UsageCounter(
            tenant_id=tenant_id,
            metric="ai_messages_per_month",
            period_start=period_start,
            count=QUOTA,
        )
    )
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    async def never(self, messages, **kwargs):
        raise AssertionError("The AI must not be called over quota.")

    monkeypatch.setattr(AIClient, "respond", never)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
    assert response.status_code == 429, response.text
    assert response.json()["code"] == "QUOTA_EXCEEDED"


def test_another_tenant_cannot_read_the_conversation(monkeypatch) -> None:
    db = make_db()
    tenant_a = register(db, EMAIL_A)
    tenant_b = register(db, EMAIL_B)
    set_plan(db, tenant_a, "TRADER")
    set_plan(db, tenant_b, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers_a = headers_for(app, db, EMAIL_A)
        headers_b = headers_for(app, db, EMAIL_B)
        sent = client.post(
            "/api/companion/messages", json={"message": "Private question"}, headers=headers_a
        )
        assert sent.status_code == 200, sent.text
        conversation_id = sent.json()["conversation_id"]

        other = client.get(f"/api/companion/conversations/{conversation_id}", headers=headers_b)
        assert other.status_code == 404, other.text
        listing = client.get("/api/companion/conversations", headers=headers_b)
        assert listing.json()["conversations"] == []
