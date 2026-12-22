from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.main import create_app, get_db
from app.models import AppUser, Base, TenantEntitlement
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode())
get_settings.cache_clear()

EMAIL = "aicreds@example.com"
PASSWORD = "correct-horse-battery-staple"
KEY = os.environ["MT5_PROFILE_ENCRYPTION_KEY"]


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session) -> str:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="ai", device_name="test"),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    return user.tenant_id


def signed_in_client(db: Session, *, plan: str | None = None) -> tuple[TestClient, dict[str, str], str]:
    tenant_id = register(db)
    if plan:
        apply_plan(db, tenant_id, plan)
        db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    login = app.state.mobile_auth_service.login_user(db, MobileAuthLoginRequest(email=EMAIL, password=PASSWORD))
    return client, {"Authorization": f"Bearer {login['session']['token']}"}, tenant_id


def close(client: TestClient, db: Session) -> None:
    client.__exit__(None, None, None)
    db.close()


def _save_creds(client, headers, *, enabled: bool = True, api_key: str = "secret-key"):
    return client.post(
        "/api/me/ai-credentials",
        json={"api_key": api_key, "model_id": "gpt-test", "api_url": "https://api.example.com/v1/chat/completions", "enabled": enabled},
        headers=headers,
    )


def test_test_endpoint_unconfigured_returns_not_ok():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        response = client.post("/api/me/ai-credentials/test", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is False
    finally:
        close(client, db)


def test_test_endpoint_configured_returns_ok(monkeypatch):
    async def fake_chat(self, messages):
        return "OK"

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers)
        assert save.status_code == 200, save.text
        response = client.post("/api/me/ai-credentials/test", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
    finally:
        close(client, db)


def test_test_endpoint_disabled_returns_not_configured():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers, enabled=False)
        assert save.status_code == 200, save.text
        response = client.post("/api/me/ai-credentials/test", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is False
        assert "not configured" in (body.get("error") or "").lower()
    finally:
        close(client, db)


def test_test_endpoint_non_member_returns_402():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan=None)
    try:
        response = client.post("/api/me/ai-credentials/test", json={}, headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["code"] == "PLAN_REQUIRED"
    finally:
        close(client, db)


def test_refresh_endpoint_unconfigured_returns_not_called():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        response = client.post("/api/me/ai-credentials/refresh", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["called"] is False
    finally:
        close(client, db)


def test_refresh_endpoint_configured_returns_bias(monkeypatch):
    async def fake_chat(self, messages):
        return '{"bias": 0.5, "tags": ["strong-dollar"]}'

    monkeypatch.setattr("app.services.ai_client.AIClient.chat", fake_chat)

    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers)
        assert save.status_code == 200, save.text
        response = client.post("/api/me/ai-credentials/refresh", json={"headlines": "Dollar rises"}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["called"] is True
        assert body["bias"] == 0.5
        assert body["tags"] == ["strong-dollar"]
    finally:
        close(client, db)


def test_refresh_endpoint_disabled_returns_not_called():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers, enabled=False)
        assert save.status_code == 200, save.text
        response = client.post("/api/me/ai-credentials/refresh", json={}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["called"] is False
    finally:
        close(client, db)


def test_refresh_endpoint_non_member_returns_402():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan=None)
    try:
        response = client.post("/api/me/ai-credentials/refresh", json={}, headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["code"] == "PLAN_REQUIRED"
    finally:
        close(client, db)


def test_get_unconfigured_returns_not_configured():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        response = client.get("/api/me/ai-credentials", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is False
        assert body["encryption_ready"] is True
    finally:
        close(client, db)


def test_get_configured_returns_serialized_fields():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers, enabled=False)
        assert save.status_code == 200, save.text
        response = client.get("/api/me/ai-credentials", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["configured"] is True
        assert body["model_id"] == "gpt-test"
        assert body["api_url"] == "https://api.example.com/v1/chat/completions"
        assert body["enabled"] is False
        assert body["api_key_configured"] is True
        assert "api_key" not in body
    finally:
        close(client, db)


def test_get_non_member_returns_402():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan=None)
    try:
        response = client.get("/api/me/ai-credentials", headers=headers)
        assert response.status_code == 402, response.text
        assert response.json()["code"] == "PLAN_REQUIRED"
    finally:
        close(client, db)


def test_post_save_success_and_update():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        first = _save_creds(client, headers)
        assert first.status_code == 200, first.text
        assert first.json()["configured"] if "configured" in first.json() else True
        assert first.json()["model_id"] == "gpt-test"

        second = client.post(
            "/api/me/ai-credentials",
            json={"api_key": "", "model_id": "gpt-new", "api_url": "", "enabled": True},
            headers=headers,
        )
        assert second.status_code == 200, second.text
        body = second.json()
        assert body["model_id"] == "gpt-new"
        assert body["api_url"] == "https://api.example.com/v1/chat/completions"
    finally:
        close(client, db)


def test_post_non_member_returns_402():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan=None)
    try:
        response = client.post(
            "/api/me/ai-credentials",
            json={"api_key": "secret", "model_id": "m", "api_url": "https://x", "enabled": True},
            headers=headers,
        )
        assert response.status_code == 402, response.text
        assert response.json()["code"] == "PLAN_REQUIRED"
    finally:
        close(client, db)


def test_disabled_state_round_trips_through_get():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        save = _save_creds(client, headers, enabled=False)
        assert save.status_code == 200, save.text
        get_resp = client.get("/api/me/ai-credentials", headers=headers)
        assert get_resp.status_code == 200
        assert get_resp.json()["enabled"] is False
        # test endpoint reports not configured when disabled
        test_resp = client.post("/api/me/ai-credentials/test", json={}, headers=headers)
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is False
    finally:
        close(client, db)


def test_administration_page_shows_ai_form_for_trader():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan="TRADER")
    try:
        page = client.get("/ui/administration", headers=headers)
        assert page.status_code == 200, page.text
        assert "ai-credentials-form" in page.text
        assert "ai_credentials.js" in page.text
        assert "AI news bias (your own key)" in page.text
    finally:
        close(client, db)


def test_administration_page_locks_ai_form_for_paper():
    db, _ = make_db()
    client, headers, _ = signed_in_client(db, plan=None)
    try:
        page = client.get("/ui/administration", headers=headers)
        assert page.status_code == 200, page.text
        assert "ai-credentials-form" not in page.text
        assert "locked-panel" in page.text
    finally:
        close(client, db)
