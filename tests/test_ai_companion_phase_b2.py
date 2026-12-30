"""Phase B2 tests: fix the Phase B review defects.

Covers: same-tenant member isolation, newest-N history, the 000051 migration
upgrade/downgrade/backfill, atomic quota reservation with daily limit, no
charge and no orphan row on AI failure, idempotency key replay, invalid mode
or personality (400), the disabled path (503) and the cross-tenant POST.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AiConversation,
    AiMessage,
    AiUsageRecord,
    AppUser,
    Base,
    TenantMembership,
    UsageCounter,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_client import AIClient, AIClientError, AIResponse
from app.services.ai_companion import AiCompanionService
from app.services.auth import MobileAuthService
from app.services.entitlements import QuotaExceeded
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"
EMAIL_A = "b2-a@example.com"
EMAIL_B = "b2-b@example.com"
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


def add_member(db: Session, tenant_id: str, email: str) -> None:
    owner = db.scalar(select(AppUser).where(AppUser.tenant_id == tenant_id))
    assert owner is not None
    user = AppUser(
        public_id=str(uuid4()),
        tenant_id=tenant_id,
        owner_id=str(uuid4()),
        email=email,
        display_name=email.split("@")[0],
        password_hash=owner.password_hash,
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(TenantMembership(tenant_id=tenant_id, user_id=user.id, role="TRADER", status="ACTIVE"))
    db.commit()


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
    calls = {"count": 0}

    async def respond(self, messages, **kwargs):
        calls["count"] += 1
        return AIResponse(text="Your stored equity is 1180.", model=MODEL, tokens_in=3, tokens_out=4)

    monkeypatch.setattr(AIClient, "respond", respond)
    return calls


def test_same_tenant_member_cannot_read_or_post_another_members_chat(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    add_member(db, tenant_id, EMAIL_B)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers_a = headers_for(app, db, EMAIL_A)
        headers_b = headers_for(app, db, EMAIL_B)
        sent = client.post(
            "/api/companion/messages",
            json={"message": "My private question"},
            headers=headers_a,
        )
        assert sent.status_code == 200, sent.text
        conversation_id = sent.json()["conversation_id"]

        read = client.get(f"/api/companion/conversations/{conversation_id}", headers=headers_b)
        assert read.status_code == 404, read.text
        listing = client.get("/api/companion/conversations", headers=headers_b)
        assert listing.status_code == 200, listing.text
        assert listing.json()["conversations"] == []

        cross_post = client.post(
            "/api/companion/messages",
            json={"message": "Add to this chat", "conversation_id": conversation_id},
            headers=headers_b,
        )
        assert cross_post.status_code == 400, cross_post.text

        # The owner still sees the conversation.
        own = client.get(f"/api/companion/conversations/{conversation_id}", headers=headers_a)
        assert own.status_code == 200
        assert [row["role"] for row in own.json()["messages"]] == ["user", "assistant"]


def test_history_returns_newest_messages_in_time_order() -> None:
    db = make_db()
    settings = Settings(
        ai_companion_enabled=True,
        ai_companion_model=MODEL,
        ai_companion_api_url=URL,
        ai_companion_api_key="test-key",
    )
    service = AiCompanionService(settings)
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    conversation = service.create_conversation(db, scope, mode="chat", personality="mentor")
    for index in range(105):
        service.append_message(
            db,
            scope,
            conversation.id,
            role="user" if index % 2 == 0 else "assistant",
            content=f"m{index}",
        )

    messages = service.list_messages(db, scope, conversation.id, limit=100)
    assert len(messages) == 100
    assert [row["content"] for row in messages] == [f"m{index}" for index in range(5, 105)]

    history = service._history(db, scope, conversation.id)
    assert len(history) == 40
    assert history[0]["content"] == "m65"
    assert history[-1]["content"] == "m104"

    other_user = TenantScope(tenant_id="tenant-a", actor_user_id=2)
    assert service.list_messages(db, other_user, conversation.id) == []
    assert service.get_conversation(db, other_user, conversation.id) is None


def test_failed_ai_call_leaves_no_charge_and_no_orphan_row(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    async def fail(self, messages, **kwargs):
        raise AIClientError("upstream down")

    monkeypatch.setattr(AIClient, "respond", fail)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
        assert response.status_code == 503, response.text

        conversations = client.get("/api/companion/conversations", headers=headers)
        assert conversations.status_code == 200
        assert conversations.json()["conversations"] == []
        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200
        body = usage.json()
        assert body["messages_today"] == 0
        assert body["messages_month"] == 0
        assert body["failed_requests"] == 1

    assert db.query(AiConversation).count() == 0
    assert db.query(AiMessage).count() == 0
    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "ai_messages_per_month"
        )
    )
    assert counter is None or int(counter.count) == 0
    record = db.scalar(select(AiUsageRecord).where(AiUsageRecord.tenant_id == tenant_id))
    assert record is not None
    assert int(record.messages) == 0


def test_duplicate_idempotency_key_returns_one_result(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    calls = fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        headers = {**headers_for(app, db, EMAIL_A), "X-Idempotency-Key": "same-intent-1"}
        first = client.post(
            "/api/companion/messages", json={"message": "How much do I have?"}, headers=headers
        )
        assert first.status_code == 200, first.text
        # A repeat still returns the stored answer when the provider is off.
        app.state.settings.ai_companion_enabled = False
        second = client.post(
            "/api/companion/messages", json={"message": "How much do I have?"}, headers=headers
        )
        assert second.status_code == 200, second.text
        assert calls["count"] == 1
        assert first.json()["message_id"] == second.json()["message_id"]
        assert first.json()["conversation_id"] == second.json()["conversation_id"]
        assert first.json()["answer"] == second.json()["answer"]

        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["messages_today"] == 1
        conversations = client.get("/api/companion/conversations", headers=headers).json()
        assert len(conversations["conversations"]) == 1
        history = client.get(
            f"/api/companion/conversations/{first.json()['conversation_id']}", headers=headers
        ).json()
        assert len(history["messages"]) == 2


def test_invalid_mode_and_personality_return_400(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    async def never(self, messages, **kwargs):
        raise AssertionError("The AI must not be called for an invalid request.")

    monkeypatch.setattr(AIClient, "respond", never)

    with TestClient(app) as client:
        enable_companion(app)
        headers = headers_for(app, db, EMAIL_A)
        bad_mode = client.post(
            "/api/companion/messages",
            json={"message": "Hello", "mode": "bogus"},
            headers=headers,
        )
        assert bad_mode.status_code == 400, bad_mode.text
        bad_personality = client.post(
            "/api/companion/messages",
            json={"message": "Hello", "personality": "bogus"},
            headers=headers,
        )
        assert bad_personality.status_code == 400, bad_personality.text

        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["messages_today"] == 0
    assert db.query(AiConversation).count() == 0


def test_disabled_companion_returns_503() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as client:
        app.state.settings.ai_companion_enabled = False
        headers = headers_for(app, db, EMAIL_A)
        response = client.post(
            "/api/companion/messages", json={"message": "Hello"}, headers=headers
        )
        assert response.status_code == 503, response.text
    assert db.query(AiConversation).count() == 0


def test_daily_limit_is_enforced_and_monthly_is_refunded(monkeypatch) -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    fake_answer(monkeypatch)

    with TestClient(app) as client:
        enable_companion(app)
        app.state.settings.ai_companion_daily_messages_trader = 1
        headers = headers_for(app, db, EMAIL_A)
        first = client.post(
            "/api/companion/messages", json={"message": "First"}, headers=headers
        )
        assert first.status_code == 200, first.text
        second = client.post(
            "/api/companion/messages", json={"message": "Second"}, headers=headers
        )
        assert second.status_code == 429, second.text
        body = second.json()
        assert body["code"] == "QUOTA_EXCEEDED"
        assert body["metric"] == "ai_messages_per_day"
        assert body["limit"] == 1
        assert body["resets_at"]

        usage = client.get("/api/companion/usage", headers=headers).json()
        assert usage["messages_today"] == 1
        assert usage["messages_month"] == 1

    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id, UsageCounter.metric == "ai_messages_per_month"
        )
    )
    assert counter is not None
    assert int(counter.count) == 1


def test_parallel_quota_requests_allow_only_one(tmp_path: Path) -> None:
    db_path = tmp_path / "b2_parallel.db"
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
            "limits": json.dumps({"ai_messages_per_month": 1}),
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
            json={"model": MODEL, "choices": [{"message": {"content": "One answer."}}]},
            request=request,
        )

    settings = Settings(
        ai_companion_enabled=True,
        ai_companion_model=MODEL,
        ai_companion_api_url=URL,
        ai_companion_api_key="test-key",
    )
    service = AiCompanionService(settings, fetcher=fetcher)
    scope = TenantScope(tenant_id="tenant-a", actor_user_id=1)
    results: dict[str, object] = {}

    def first_request() -> None:
        session = factory()
        try:
            results["reply"] = asyncio.run(service.ask(session, scope, message="First"))
        except Exception as exc:  # pragma: no cover - asserted below
            results["error"] = exc
        finally:
            session.close()

    thread = threading.Thread(target=first_request)
    thread.start()
    assert started.wait(5), "The first request did not reach the AI call."

    second = factory()
    try:
        with pytest.raises(QuotaExceeded) as excinfo:
            asyncio.run(service.ask(second, scope, message="Second"))
        assert excinfo.value.metric == "ai_messages_per_month"
    finally:
        second.close()

    release.set()
    thread.join(10)
    assert not thread.is_alive()
    assert "error" not in results, results.get("error")
    assert results["reply"]["answer"] == "One answer."
    assert calls["count"] == 1

    check = factory()
    try:
        counter = check.scalar(
            select(UsageCounter).where(
                UsageCounter.tenant_id == "tenant-a",
                UsageCounter.metric == "ai_messages_per_month",
            )
        )
        assert counter is not None
        assert int(counter.count) == 1
        assert check.query(AiConversation).count() == 1
    finally:
        check.close()


def _alembic_config(db_path: Path) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return config


def test_migration_000051_upgrade_downgrade_and_backfill(tmp_path: Path) -> None:
    db_path = tmp_path / "b2_migration.db"
    config = _alembic_config(db_path)
    command.upgrade(config, "20261226_000050_ai_companion")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")

    now = datetime.now(UTC).isoformat()
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE plans SET features_json = :features, limits_json = :limits, updated_at = :now "
                "WHERE code = 'TRADER'"
            ),
            {
                "features": json.dumps(["ai.news"]),
                "limits": json.dumps({"max_profiles": 5}),
                "now": now,
            },
        )
        for tenant_id, plan_code, features, limits in (
            (
                "t1",
                "TRADER",
                json.dumps(["ai.news"]),
                json.dumps({}),
            ),
            (
                "t2",
                "DESK",
                json.dumps([]),
                json.dumps({}),
            ),
            (
                "t3",
                "ENTERPRISE",
                json.dumps(["ai.news"]),
                json.dumps({"max_members": 3}),
            ),
            (
                "t4",
                "PAPER",
                json.dumps(["exec.paper"]),
                json.dumps({"max_profiles": 1}),
            ),
        ):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                    "VALUES (:id, :id, 'PERSONAL', 'ACTIVE', :now, :now)"
                ),
                {"id": tenant_id, "now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO tenant_entitlements "
                    "(tenant_id, plan_code, max_profiles, max_active_workers, live_execution_allowed, "
                    "features_json, limits_json, status, source, updated_at) "
                    "VALUES (:tenant_id, :plan_code, 1, 1, 0, :features, :limits, 'ACTIVE', 'PLAN', :now)"
                ),
                {
                    "tenant_id": tenant_id,
                    "plan_code": plan_code,
                    "features": features,
                    "limits": limits,
                    "now": now,
                },
            )

    command.upgrade(config, "head")

    columns = {column["name"] for column in inspect(engine).get_columns("ai_messages")}
    assert "idempotency_key" in columns
    indexes = {index["name"] for index in inspect(engine).get_indexes("ai_messages")}
    assert "uq_ai_messages_tenant_idempotency" in indexes

    with engine.connect() as connection:
        plan = connection.execute(
            text("SELECT features_json, limits_json FROM plans WHERE code = 'TRADER'")
        ).one()
        assert "ai.companion" in json.loads(plan[0])
        assert json.loads(plan[1])["ai_messages_per_month"] == 3000

        rows = {
            row[0]: (json.loads(row[1]), json.loads(row[2]))
            for row in connection.execute(
                text("SELECT tenant_id, features_json, limits_json FROM tenant_entitlements")
            )
        }
        # Non-empty features, empty limits: feature and the full limit set filled.
        t1_features, t1_limits = rows["t1"]
        assert "ai.companion" in t1_features
        assert t1_limits["ai_messages_per_month"] == 3000
        assert t1_limits["max_profiles"] == 1
        # Empty features: catalog resolves features, but limits are explicit.
        t2_features, t2_limits = rows["t2"]
        assert t2_features == []
        assert t2_limits["ai_messages_per_month"] == 12000
        assert t2_limits["max_profiles"] == 15
        # Custom stored limit is kept and the missing message limit is added.
        t3_features, t3_limits = rows["t3"]
        assert "ai.companion" in t3_features
        assert t3_limits["max_members"] == 3
        assert t3_limits["ai_messages_per_month"] == 100000
        # PAPER gets the feature and its monthly message limit at head.
        t4_features, t4_limits = rows["t4"]
        assert "ai.companion" in t4_features
        assert t4_limits["ai_messages_per_month"] == 300
        assert t4_limits["max_profiles"] == 1

    command.downgrade(config, "20261226_000050_ai_companion")
    columns = {column["name"] for column in inspect(engine).get_columns("ai_messages")}
    assert "idempotency_key" not in columns
    with engine.connect() as connection:
        plan = connection.execute(
            text("SELECT features_json, limits_json FROM plans WHERE code = 'TRADER'")
        ).one()
        assert "ai.companion" not in json.loads(plan[0])
        assert "ai_messages_per_month" not in json.loads(plan[1])
        rows = {
            row[0]: (json.loads(row[1]), json.loads(row[2]))
            for row in connection.execute(
                text("SELECT tenant_id, features_json, limits_json FROM tenant_entitlements")
            )
        }
        assert "ai.companion" not in rows["t1"][0]
        assert "ai_messages_per_month" not in rows["t1"][1]
        assert "ai.companion" not in rows["t3"][0]
        assert "ai_messages_per_month" not in rows["t3"][1]
        assert "ai.companion" not in rows["t4"][0]
        assert "ai_messages_per_month" not in rows["t4"][1]
