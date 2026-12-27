"""Phase V3 tests for streaming companion replies.

Covers: one completed SSE stream counts one use, a failed stream leaves no
charge and no orphan row, a stream closed after a partial delta cleans up, the
provider SSE parser joins text and tool-call pieces, the page keeps its
same-origin CSP and local scripts, and the page uses real stream events.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AiConversation,
    AiIdempotencyKey,
    AiMessage,
    AppUser,
    Base,
    UsageCounter,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_client import AIClient, AIClientError, AIResponse
from app.services.ai_companion import SAFE_ANSWER, AiCompanionService
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"
EMAIL = "phase-v3@example.com"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "app" / "templates" / "pages" / "companion.html"
SCRIPT_PATH = PROJECT_ROOT / "app" / "static" / "js" / "companion.js"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def settings(**overrides) -> Settings:
    values = {
        "ai_companion_enabled": True,
        "ai_companion_model": MODEL,
        "ai_companion_api_url": URL,
        "ai_companion_api_key": "test-key",
    }
    values.update(overrides)
    return Settings(**values)


def register(db: Session, email: str = EMAIL) -> tuple[str, int]:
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
    return user.tenant_id, user.id


def set_plan(db: Session, tenant_id: str, plan: str = "TRADER") -> None:
    apply_plan(db, tenant_id, plan)
    db.commit()


def headers_for(app, db: Session, email: str = EMAIL) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


def enable_companion(app) -> None:
    app.state.settings.ai_companion_enabled = True
    app.state.settings.ai_companion_model = MODEL
    app.state.settings.ai_companion_api_url = URL
    app.state.settings.ai_companion_api_key = "test-key"


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in text.strip().split("\n\n"):
        name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((name, json.loads("\n".join(data_lines))))
    return events


def test_completed_stream_counts_one_use_and_stores_one_answer(monkeypatch) -> None:
    db = make_db()
    tenant_id, _ = register(db)
    set_plan(db, tenant_id)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    async def fake_stream(self, messages, **kwargs):
        yield {"type": "delta", "text": "Your stored equity "}
        yield {"type": "delta", "text": "is 1180."}
        yield {
            "type": "done",
            "response": AIResponse(
                text="Your stored equity is 1180.",
                model=MODEL,
                tokens_in=3,
                tokens_out=4,
            ),
        }

    monkeypatch.setattr(AIClient, "respond_stream", fake_stream)

    with TestClient(app) as client:
        enable_companion(app)
        headers = {**headers_for(app, db), "X-Idempotency-Key": "phase-v3-complete"}
        response = client.post(
            "/api/companion/messages/stream",
            json={"message": "How much do I have?", "mode": "advice"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(response.text)
        names = [name for name, _ in events]
        assert names[0] == "start"
        assert names[-1] == "done"
        deltas = [data["text"] for name, data in events if name == "delta"]
        assert len(deltas) >= 2
        assert "".join(deltas) == "Your stored equity is 1180."
        done = events[-1][1]
        assert done["answer"] == "Your stored equity is 1180."
        assert done["conversation_id"]
        assert done["message_id"]

        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        body = usage.json()
        assert body["messages_today"] == 1
        assert body["messages_month"] == 1
        assert body["tokens_month"] == 7
        assert body["failed_requests"] == 0

        history = client.get(
            f"/api/companion/conversations/{done['conversation_id']}", headers=headers
        )
        assert history.status_code == 200, history.text
        messages = history.json()["messages"]
        assert [row["role"] for row in messages] == ["user", "assistant"]
        assert messages[-1]["content"] == "Your stored equity is 1180."

    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id,
            UsageCounter.metric == "ai_messages_per_month",
        )
    )
    assert counter is not None and counter.count == 1
    claim = db.scalar(select(AiIdempotencyKey))
    assert claim is not None and claim.status == "COMPLETE"


def test_failed_stream_leaves_no_charge_and_no_orphan_row(monkeypatch) -> None:
    db = make_db()
    tenant_id, _ = register(db)
    set_plan(db, tenant_id)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    async def failing_stream(self, messages, **kwargs):
        if False:
            yield {}
        raise AIClientError("AI endpoint failed.")

    monkeypatch.setattr(AIClient, "respond_stream", failing_stream)

    with TestClient(app) as client:
        enable_companion(app)
        headers = {**headers_for(app, db), "X-Idempotency-Key": "phase-v3-failed"}
        response = client.post(
            "/api/companion/messages/stream",
            json={"message": "Will this leave a charge?"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        events = parse_sse(response.text)
        assert events[0][0] == "start"
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "AI_UNAVAILABLE"

        usage = client.get("/api/companion/usage", headers=headers)
        assert usage.status_code == 200, usage.text
        body = usage.json()
        assert body["messages_today"] == 0
        assert body["messages_month"] == 0
        assert body["failed_requests"] == 1

    assert db.scalars(select(AiConversation)).all() == []
    assert db.scalars(select(AiMessage)).all() == []
    assert db.scalar(select(AiIdempotencyKey)) is None
    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id,
            UsageCounter.metric == "ai_messages_per_month",
        )
    )
    assert counter is not None and counter.count == 0


def test_stream_closed_after_partial_text_cleans_up() -> None:
    db = make_db()
    tenant_id, user_id = register(db)
    set_plan(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id, actor_user_id=user_id)
    service = AiCompanionService(settings())

    async def fake_lines(url, headers, payload):
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Part one. "}}]}'
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Part two."}}]}'
        yield 'data: {"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":3}}'
        yield "data: [DONE]"

    service._stream_fetcher = fake_lines

    async def scenario():
        prep = await service.prepare_ask(
            db,
            scope,
            message="Give me a long answer.",
            idempotency_key="phase-v3-close",
        )
        generator = service.stream_prepared(db, scope, prep)
        first = await anext(generator)
        assert first["event"] == "start"
        second = await anext(generator)
        assert second["event"] == "delta"
        assert second["text"].startswith("Part one.")
        await generator.aclose()

    asyncio.run(scenario())
    assert db.scalars(select(AiConversation)).all() == []
    assert db.scalars(select(AiMessage)).all() == []
    assert db.scalar(select(AiIdempotencyKey)) is None
    usage = service.usage_snapshot(db, scope)
    assert usage["messages_today"] == 0
    assert usage["messages_month"] == 0
    assert usage["failed_requests"] == 1
    counter = db.scalar(
        select(UsageCounter).where(
            UsageCounter.tenant_id == tenant_id,
            UsageCounter.metric == "ai_messages_per_month",
        )
    )
    assert counter is not None and counter.count == 0


def test_checked_text_streams_live_before_provider_finishes() -> None:
    db = make_db()
    tenant_id, user_id = register(db)
    set_plan(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id, actor_user_id=user_id)
    service = AiCompanionService(settings())
    release = asyncio.Event()

    async def fake_lines(url, headers, payload):
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"First sentence. "}}]}'
        await release.wait()
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Second sentence."}}]}'
        yield 'data: {"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":3}}'
        yield "data: [DONE]"

    service._stream_fetcher = fake_lines

    async def scenario():
        prep = await service.prepare_ask(
            db,
            scope,
            message="Give me two sentences.",
            idempotency_key="phase-v3-live",
        )
        generator = service.stream_prepared(db, scope, prep)
        assert (await anext(generator))["event"] == "start"
        first_delta = await asyncio.wait_for(anext(generator), timeout=1.0)
        assert first_delta == {"event": "delta", "text": "First sentence. "}
        assert not release.is_set()
        release.set()
        rest = [event async for event in generator]
        delta_text = "".join(
            event["text"]
            for event in [first_delta, *rest]
            if event["event"] == "delta"
        )
        assert delta_text == "First sentence. Second sentence."
        done = rest[-1]
        assert done["event"] == "done"
        assert done["answer"] == "First sentence. Second sentence."

    asyncio.run(scenario())
    usage = service.usage_snapshot(db, scope)
    assert usage["messages_today"] == 1
    assert usage["failed_requests"] == 0


def test_stream_resets_and_never_shows_an_unsafe_sentence() -> None:
    db = make_db()
    tenant_id, user_id = register(db)
    set_plan(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id, actor_user_id=user_id)
    service = AiCompanionService(settings())

    async def fake_lines(url, headers, payload):
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Your stored equity is 1180. "}}]}'
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"This untested strategy is profitable and it will win."}}]}'
        yield 'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":5}}'
        yield "data: [DONE]"

    service._stream_fetcher = fake_lines

    async def scenario():
        prep = await service.prepare_ask(
            db,
            scope,
            message="Is this new strategy profitable?",
            mode="education",
            idempotency_key="phase-v3-unsafe",
        )
        return [event async for event in service.stream_prepared(db, scope, prep)]

    events = asyncio.run(scenario())
    names = [event["event"] for event in events]
    assert names[0] == "start"
    assert "reset" in names
    reset_index = names.index("reset")
    safe_deltas = "".join(
        event["text"]
        for event in events[reset_index + 1:]
        if event["event"] == "delta"
    )
    assert safe_deltas == SAFE_ANSWER
    for event in events:
        if event["event"] == "delta":
            assert "untested strategy is profitable" not in event["text"].lower()
            assert "will win" not in event["text"].lower()
    done = events[-1]
    assert done["event"] == "done"
    assert done["answer"] == SAFE_ANSWER
    history = service.list_messages(db, scope, done["conversation_id"])
    assert history[-1]["content"] == SAFE_ANSWER


def test_provider_stream_parser_joins_text_tools_and_usage() -> None:
    async def lines(url, headers, payload):
        assert payload["stream"] is True
        assert payload["stream_options"] == {"include_usage": True}
        assert headers["Accept"] == "text/event-stream"
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Hello "}}]}'
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"world"}}]}'
        yield 'data: {"model":"test-model","choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"get_","arguments":"{\\"symbol\\":"}}]}}]}'
        yield 'data: {"model":"test-model","choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"risk_capacity","arguments":"\\"EURUSD\\"}"}}]}}]}'
        yield 'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":7}}'
        yield "data: [DONE]"

    client = AIClient(
        api_key="test-key",
        model_id=MODEL,
        api_url=URL,
        stream_fetcher=lines,
    )

    async def collect():
        return [event async for event in client.respond_stream([{"role": "user", "content": "Hi"}])]

    events = asyncio.run(collect())
    deltas = [event["text"] for event in events if event["type"] == "delta"]
    assert deltas == ["Hello ", "world"]
    done = events[-1]
    assert done["type"] == "done"
    response = done["response"]
    assert response.text == "Hello world"
    assert response.tokens_in == 5
    assert response.tokens_out == 7
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0]["function"]["name"] == "get_risk_capacity"
    assert response.tool_calls[0]["function"]["arguments"] == '{"symbol":"EURUSD"}'


def test_stream_usage_is_recorded_and_missing_usage_still_works() -> None:
    db = make_db()
    tenant_id, user_id = register(db)
    set_plan(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id, actor_user_id=user_id)
    service = AiCompanionService(settings())
    captured: list[dict] = []

    async def with_usage(url, headers, payload):
        captured.append(payload)
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"Usage answer."}}]}'
        yield 'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":7}}'
        yield "data: [DONE]"

    service._stream_fetcher = with_usage

    async def first():
        prep = await service.prepare_ask(
            db,
            scope,
            message="Give me a usage answer.",
            idempotency_key="phase-v3-usage",
        )
        return [event async for event in service.stream_prepared(db, scope, prep)]

    events = asyncio.run(first())
    assert captured[0]["stream_options"] == {"include_usage": True}
    done = events[-1]
    assert done["event"] == "done"
    assert done["tokens_in"] == 5
    assert done["tokens_out"] == 7
    usage = service.usage_snapshot(db, scope)
    assert usage["tokens_in_month"] == 5
    assert usage["tokens_out_month"] == 7
    assert usage["tokens_month"] == 12
    assert usage["failed_requests"] == 0

    async def without_usage(url, headers, payload):
        captured.append(payload)
        yield 'data: {"model":"test-model","choices":[{"delta":{"content":"No usage answer."}}]}'
        yield "data: [DONE]"

    service._stream_fetcher = without_usage
    service._cache = {}

    async def second():
        prep = await service.prepare_ask(
            db,
            scope,
            message="Give me an answer with no usage.",
            idempotency_key="phase-v3-no-usage",
        )
        return [event async for event in service.stream_prepared(db, scope, prep)]

    events = asyncio.run(second())
    assert captured[1]["stream_options"] == {"include_usage": True}
    done = events[-1]
    assert done["event"] == "done"
    assert done["answer"] == "No usage answer."
    assert done["tokens_in"] == 0
    assert done["tokens_out"] == 0
    usage = service.usage_snapshot(db, scope)
    assert usage["messages_today"] == 2
    assert usage["tokens_month"] == 12
    assert usage["failed_requests"] == 0


def test_stream_page_keeps_csp_and_uses_real_stream_events() -> None:
    db = make_db()
    tenant_id, _ = register(db)
    set_plan(db, tenant_id)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.settings.ai_companion_enabled = False
        headers = headers_for(app, db)
        page = client.get("/ui/companion", headers=headers)
    assert page.status_code == 200, page.text
    csp = page.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "connect-src 'self'" in csp
    assert "https://unpkg.com" not in page.text
    assert "http://" not in page.text

    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    assert 'id="companion-typing"' in template
    assert "Beacon AI is typing" in template

    script = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "/api/companion/messages/stream" in script
    assert "function consumeSse" in script
    assert "function sendMessageStream" in script
    assert 'if (name === "delta")' in script
    assert 'else if (name === "reset")' in script
    assert 'else if (name === "done")' in script
    assert 'else if (name === "error")' in script
    assert 'setStatus("Beacon AI is reading your data.", "", "thinking");' in script
    assert 'setStatus("", "", "idle");' in script
    assert "setInterval" not in script
    assert "fetch(\"/api/companion/messages/stream\"" in script or "fetch('/api/companion/messages/stream'" in script
    assert "http://" not in script
    assert "https://unpkg.com" not in script
