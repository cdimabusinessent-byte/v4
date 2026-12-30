"""Phase C tests: plans, cost, cache, summary and admin usage report.

Covers: a locked snapshot 402, quota 429 with reset time, summary keeps history short,
cache reuse, usage fields on the page, BYOK skips the platform quota, a BYOK
call does not count against the platform allowance, and the admin report.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.main import create_app, get_db
from app.models import (
    AiConversation,
    AiIdempotencyKey,
    AiMessage,
    AppUser,
    Base,
    TenantEntitlement,
    TenantMembership,
    UsageCounter,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_client import AIClient, AIResponse
from app.services.ai_companion import AICompanionConflict, AiCompanionService
from app.services.ai_credentials import AiCredentialService
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"
EMAIL_A = "phase-c@example.com"
QUOTA = 3000
PROJECT_ROOT = Path(__file__).resolve().parents[1]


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


def user_for(db: Session, email: str) -> AppUser:
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user


def set_plan(db: Session, tenant_id: str, plan: str) -> None:
    apply_plan(db, tenant_id, plan)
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
    settings.ai_companion_api_url = URL
    settings.ai_companion_api_key = "test-key"


def fake_answer(monkeypatch):
    async def respond(self, messages, **kwargs):
        return AIResponse(text="Your stored equity is 1180.", model=MODEL, tokens_in=3, tokens_out=4)

    monkeypatch.setattr(AIClient, "respond", respond)


def enable_byok(app, db: Session, tenant_id: str, user_id: int) -> None:
    app.state.settings.mt5_profile_encryption_key = Fernet.generate_key().decode()
    service = AiCredentialService(app.state.settings)
    service.save(
        db,
        TenantScope(tenant_id=tenant_id, actor_user_id=user_id),
        api_key="tenant-own-key",
        model_id=MODEL,
        api_url=URL,
        enabled=True,
    )


def disable_byok(app, db: Session, tenant_id: str, user_id: int) -> None:
    service = AiCredentialService(app.state.settings)
    service.save(
        db,
        TenantScope(tenant_id=tenant_id, actor_user_id=user_id),
        api_key="",
        model_id=MODEL,
        api_url=URL,
        enabled=False,
    )


def test_plan_without_companion_gets_402_on_message(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    row = db.get(TenantEntitlement, tenant_id)
    assert row is not None
    row.features_json = json.dumps(["exec.paper"])
    db.add(row)
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
    assert response.status_code == 402, response.text
    assert response.json()["code"] == "PLAN_REQUIRED"


def test_usage_fields_and_page_show_limits(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        app.state.settings.ai_companion_daily_messages_trader = 100
        headers = headers_for(app, db, EMAIL_A)
        sent = client.post(
            "/api/companion/messages", json={"message": "How much do I have?"}, headers=headers
        )
        assert sent.status_code == 200, sent.text

        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        body = usage.json()
        assert body["plan"] == "TRADER"
        assert body["messages_today"] == 1
        assert body["messages_per_day"] == 100
        assert body["messages_left_today"] == 99
        assert body["messages_month"] == 1
        assert body["tokens_month"] == 7
        assert body["tokens_per_month"] == 200000
        assert body["tokens_left_month"] == 200000 - 7
        assert body["byok"] is False
        assert body["key_source"] == "platform"

        page = client.get("/ui/companion", headers=headers)
        assert page.status_code == 200, page.text
        assert "Messages left today: 99 of 100" in page.text
        assert "Tokens used this month: 7 of 200000" in page.text
        assert "Plan: TRADER" in page.text
        assert "platform API key" in page.text


def test_quota_refuses_with_429_and_reset_time(monkeypatch) -> None:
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
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
    assert response.status_code == 429, response.text
    body = response.json()
    assert body["code"] == "QUOTA_EXCEEDED"
    assert body["metric"] == "ai_messages_per_month"
    assert body["limit"] == QUOTA
    assert body["used"] == QUOTA
    resets_at = datetime.fromisoformat(body["resets_at"])
    assert resets_at > now
    assert response.headers.get("Retry-After")


def test_summary_keeps_history_short() -> None:
    captured: list[dict] = []

    async def fetcher(url, headers, payload):
        captured.append(payload)
        import httpx

        request = httpx.Request("POST", url)
        system = payload["messages"][0]["content"]
        if "Summarize the earlier conversation" in system:
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "choices": [{"message": {"content": "Earlier chat summary."}}],
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{"message": {"content": "Final answer."}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
            request=request,
        )

    from app.config import Settings

    settings = Settings(
        ai_companion_enabled=True,
        ai_companion_model=MODEL,
        ai_companion_api_url=URL,
        ai_companion_api_key="test-key",
        ai_companion_history_turns=2,
        ai_companion_cache_seconds=0,
    )
    db = make_db()
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    service = AiCompanionService(settings, fetcher=fetcher)
    conversation = service.create_conversation(db, scope, mode="advice", personality="mentor")
    for index in range(12):
        service.append_message(
            db,
            scope,
            conversation.id,
            role="user" if index % 2 == 0 else "assistant",
            content=f"turn {index}",
        )

    reply = asyncio.run(
        service.ask(db, scope, message="Now?", conversation_id=conversation.id)
    )
    assert reply["answer"] == "Final answer."
    stored = service.get_conversation(db, scope, conversation.id)
    assert stored is not None
    assert stored.summary == "Earlier chat summary."
    assert stored.summary_updated_at is not None
    # One summary call and one answer call.
    assert len(captured) == 2
    answer_payload = captured[1]
    system = answer_payload["messages"][0]["content"]
    assert "Earlier chat summary." in system
    turns = [m for m in answer_payload["messages"][1:] if m["role"] in {"user", "assistant"}]
    assert len(turns) == 5  # 2 history turns (4 messages) plus the new question


def test_cache_reuses_answer_within_ttl() -> None:
    calls = {"count": 0}

    async def respond(self, messages, **kwargs):
        calls["count"] += 1
        return AIResponse(text="Cached answer.", model=MODEL, tokens_in=3, tokens_out=4)

    from app.config import Settings

    # Direct monkeypatch of the class method is simpler than a fetcher here.
    original = AIClient.respond
    AIClient.respond = respond  # type: ignore[method-assign]
    try:
        settings = Settings(
            ai_companion_enabled=True,
            ai_companion_model=MODEL,
            ai_companion_api_url=URL,
            ai_companion_api_key="test-key",
            ai_companion_cache_seconds=60,
        )
        db = make_db()
        scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
        service = AiCompanionService(settings)
        first = asyncio.run(service.ask(db, scope, message="Same question"))
        second = asyncio.run(service.ask(db, scope, message="Same question"))
    finally:
        AIClient.respond = original  # type: ignore[method-assign]

    assert first["answer"] == "Cached answer."
    assert second["answer"] == "Cached answer."
    assert calls["count"] == 1
    assert first["tokens_in"] == 3
    assert second["tokens_in"] == 0
    assert second["tokens_out"] == 0


def test_byok_path_skips_platform_quota(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    user = user_for(db, EMAIL_A)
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
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        enable_byok(app, db, tenant_id, user.id)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello via my key"}, headers=headers
        )
        assert response.status_code == 200, response.text
        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["byok"] is True
        assert usage["key_source"] == "byok"
        assert usage["messages_today"] == 0
        assert usage["messages_month"] == 0
        assert usage["tokens_month"] == 7
        page = client.get("/ui/companion", headers=headers)
        assert "BYOK" in page.text

    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "ai_messages_per_month"
        )
    )
    assert counter is not None
    assert int(counter.count) == QUOTA


def test_byok_call_does_not_count_against_platform_allowance(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    user = user_for(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        app.state.settings.ai_companion_daily_messages_trader = 2
        enable_byok(app, db, tenant_id, user.id)
        headers = headers_for(app, db, EMAIL_A)

        byok_send = client.post(
            "/api/companion/messages", json={"message": "Byok question"}, headers=headers
        )
        assert byok_send.status_code == 200, byok_send.text

        disable_byok(app, db, tenant_id, user.id)
        for index in range(2):
            platform = client.post(
                "/api/companion/messages",
                json={"message": f"Platform question {index}"},
                headers=headers,
            )
            assert platform.status_code == 200, platform.text
        third = client.post(
            "/api/companion/messages",
            json={"message": "Platform question 3"},
            headers=headers,
        )
        assert third.status_code == 429, third.text
        assert third.json()["metric"] == "ai_messages_per_day"

        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["messages_today"] == 2
        assert usage["messages_left_today"] == 0

    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "ai_messages_per_month"
        )
    )
    assert counter is not None
    assert int(counter.count) == 2


def test_admin_usage_report_needs_platform_admin_and_reports_totals(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    user = user_for(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        app.state.settings.saas_platform_admin_enabled = True
        headers = headers_for(app, db, EMAIL_A)
        sent = client.post(
            "/api/companion/messages", json={"message": "Count me"}, headers=headers
        )
        assert sent.status_code == 200, sent.text

        denied = client.get("/api/companion/admin/usage", headers=headers)
        assert denied.status_code == 403, denied.text

        membership = db.scalar(
            select(TenantMembership).where(TenantMembership.user_id == user.id)
        )
        assert membership is not None
        membership.role = "PLATFORM_ADMIN"
        db.add(membership)
        db.commit()
        admin_headers = headers_for(app, db, EMAIL_A)
        report = client.get("/api/companion/admin/usage", headers=admin_headers)
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["month"] == datetime.now(UTC).strftime("%Y-%m")
        assert body["totals"]["tenants"] == 1
        assert body["totals"]["messages_month"] == 1
        assert body["totals"]["quota_used_month"] == 1
        assert body["totals"]["tokens_month"] == 7
        assert body["totals"]["byok_tenants"] == 0
        row = next(item for item in body["tenants"] if item["tenant_id"] == tenant_id)
        assert row["plan"] == "TRADER"
        assert row["tokens_month"] == 7
        assert row["messages_month"] == 1
        assert "api_key" not in json_text(report)

        bad_month = client.get("/api/companion/admin/usage?month=2026-13", headers=admin_headers)
        assert bad_month.status_code == 400, bad_month.text


def json_text(response) -> str:
    return json.dumps(response.json())


def test_cached_answer_still_counts_toward_quota(monkeypatch) -> None:
    calls = {"count": 0}

    async def respond(self, messages, **kwargs):
        calls["count"] += 1
        return AIResponse(text="Cached answer.", model=MODEL, tokens_in=3, tokens_out=4)

    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    monkeypatch.setattr(AIClient, "respond", respond)

    with TestClient(app) as client:
        enable_companion(app)
        app.state.settings.ai_companion_daily_messages_trader = 2
        app.state.settings.ai_companion_cache_seconds = 60
        headers = headers_for(app, db, EMAIL_A)
        first = client.post(
            "/api/companion/messages", json={"message": "Same question"}, headers=headers
        )
        assert first.status_code == 200, first.text
        second = client.post(
            "/api/companion/messages", json={"message": "Same question"}, headers=headers
        )
        assert second.status_code == 200, second.text
        assert second.json()["answer"] == "Cached answer."
        assert calls["count"] == 1

        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["messages_today"] == 2
        assert usage["messages_left_today"] == 0
        assert usage["messages_month"] == 2
        assert usage["tokens_month"] == 7

        third = client.post(
            "/api/companion/messages", json={"message": "Same question"}, headers=headers
        )
        assert third.status_code == 429, third.text
        assert third.json()["metric"] == "ai_messages_per_day"
        assert calls["count"] == 1
        app.state.settings.ai_companion_daily_messages_trader = 100

    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "ai_messages_per_month"
        )
    )
    assert counter is not None
    assert int(counter.count) == 2


def test_concurrent_idempotency_key_is_guarded(tmp_path: Path) -> None:
    db_path = tmp_path / "phase_c_idempotency.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False, "timeout": 10}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    setup = factory()
    setup.execute(
        text(
            "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
            "VALUES ('tenant-a', 'A', 'PERSONAL', 'ACTIVE', datetime('now'), datetime('now'))"
        )
    )
    setup.execute(
        text(
            "INSERT INTO tenant_entitlements "
            "(tenant_id, plan_code, max_profiles, max_active_workers, live_execution_allowed, "
            "features_json, limits_json, status, source, updated_at) "
            "VALUES ('tenant-a', 'TRADER', 5, 1, 1, :features, :limits, 'ACTIVE', 'PLAN', datetime('now'))"
        ),
        {
            "features": json.dumps(["ai.companion"]),
            "limits": json.dumps({"ai_messages_per_month": 10}),
        },
    )
    setup.commit()
    setup.close()

    started = threading.Event()
    release = threading.Event()
    calls = {"count": 0}

    async def fetcher(url, headers, payload):
        calls["count"] += 1
        started.set()
        release.wait(5)
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            json={"model": MODEL, "choices": [{"message": {"content": "One guarded answer."}}]},
            request=request,
        )

    from app.config import Settings

    settings = Settings(
        ai_companion_enabled=True,
        ai_companion_model=MODEL,
        ai_companion_api_url=URL,
        ai_companion_api_key="test-key",
        ai_companion_cache_seconds=0,
        ai_companion_daily_messages_trader=100,
    )
    service = AiCompanionService(settings, fetcher=fetcher)
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    results: dict[str, object] = {}

    def first_request() -> None:
        session = factory()
        try:
            results["reply"] = asyncio.run(
                service.ask(
                    session, scope, message="Same key", idempotency_key="concurrent-key-1"
                )
            )
        except Exception as exc:  # pragma: no cover - asserted below
            results["error"] = exc
        finally:
            session.close()

    thread = threading.Thread(target=first_request)
    thread.start()
    assert started.wait(5), "The first request did not reach the AI call."

    second = factory()
    try:
        with pytest.raises(AICompanionConflict):
            asyncio.run(
                service.ask(
                    second, scope, message="Same key", idempotency_key="concurrent-key-1"
                )
            )
    finally:
        second.close()

    release.set()
    thread.join(10)
    assert not thread.is_alive()
    assert "error" not in results, results.get("error")
    first = results["reply"]
    assert first["answer"] == "One guarded answer."
    assert calls["count"] == 1

    replay_session = factory()
    try:
        replay = asyncio.run(
            service.ask(
                replay_session, scope, message="Same key", idempotency_key="concurrent-key-1"
            )
        )
    finally:
        replay_session.close()
    assert replay["message_id"] == first["message_id"]
    assert replay["conversation_id"] == first["conversation_id"]
    assert calls["count"] == 1

    check = factory()
    try:
        assert check.query(AiConversation).count() == 1
        assert check.query(AiMessage).count() == 2
        counter = check.scalar(
            select(UsageCounter).where(
                UsageCounter.tenant_id == "tenant-a",
                UsageCounter.metric == "ai_messages_per_month",
            )
        )
        assert counter is not None
        assert int(counter.count) == 1
        claim = check.scalar(
            select(AiIdempotencyKey).where(AiIdempotencyKey.tenant_id == "tenant-a")
        )
        assert claim is not None
        assert claim.status == "COMPLETE"
        assert int(claim.message_id) == int(first["message_id"])
    finally:
        check.close()


def test_migration_000052_idempotency_table_upgrades_and_downgrades(tmp_path: Path) -> None:
    db_path = tmp_path / "phase_c_migration.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(config, "20261226_000051_ai_companion_plan")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    assert "ai_idempotency_keys" not in set(inspect(engine).get_table_names())

    command.upgrade(config, "head")
    assert "ai_idempotency_keys" in set(inspect(engine).get_table_names())
    constraints = inspect(engine).get_unique_constraints("ai_idempotency_keys")
    assert any(
        tuple(item["column_names"]) == ("tenant_id", "idempotency_key")
        for item in constraints
    )
    assert "ai_idempotency_keys" in Base.metadata.tables
    from app.services.rls_manifest import RLS_TENANT_TABLES

    assert "ai_idempotency_keys" in RLS_TENANT_TABLES

    command.downgrade(config, "20261226_000051_ai_companion_plan")
    assert "ai_idempotency_keys" not in set(inspect(engine).get_table_names())
    engine.dispose()
