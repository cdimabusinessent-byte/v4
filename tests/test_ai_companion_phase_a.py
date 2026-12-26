"""Phase A tests for the AI Companion (docs/AI_COMPANION_PLAN.md).

Covers: settings defaults, the read-only tool registry, the context package
(tenant scoping, JSON safety, caps, missing values), the tool-capable AI
client call, conversation storage, key redaction, and the migration.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from alembic import command
from app.config import Settings
from app.models import (
    AccountRiskLedger,
    AiMessage,
    Base,
    PaperAccount,
    PositionManagementState,
    Trade,
)
from app.services.ai_client import AIClient, AIClientError
from app.services.ai_companion import (
    ALLOWED_TOOL_PREFIXES,
    FORBIDDEN_TOOL_PREFIXES,
    COMPANION_TOOLS,
    AICompanionUnavailable,
    AiCompanionService,
    tool_names,
)
from app.services.plans import apply_plan
from app.services.rls_manifest import RLS_TENANT_TABLES
from app.services.tenancy import TenantScope

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRET = "sk-phase-a-secret"
MODEL = "test-model"
URL = "https://api.example.com/v1/chat/completions"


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
        "ai_companion_api_key": SECRET,
    }
    values.update(overrides)
    return Settings(**values)


def scope(tenant_id: str = "tenant-a", user_id: int | None = 1) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=user_id)


def add_ledger(db: Session, tenant_id: str, *, scope_name: str, equity: float, start: float) -> None:
    db.add(
        AccountRiskLedger(
            account_scope=scope_name,
            tenant_id=tenant_id,
            current_day="2026-12-26",
            current_week="2026-W52",
            day_start_equity=start,
            week_start_equity=start,
            high_water_equity=max(start, equity),
            current_equity=equity,
            consecutive_losses=2,
        )
    )
    db.commit()


def add_position(db: Session, tenant_id: str, index: int) -> None:
    trade = Trade(
        tenant_id=tenant_id,
        symbol=f"EURUSD{index}z",
        side="BUY",
        quantity=0.01,
        price=1.1,
        quote_amount=11.0,
        rsi_value=50.0,
        signal="BUY",
        status="FILLED",
    )
    db.add(trade)
    db.flush()
    db.add(
        PositionManagementState(
            tenant_id=tenant_id,
            entry_trade_id=trade.id,
            execution_symbol=trade.symbol,
            stage="OPEN",
            entry_price=1.1,
            initial_stop=1.09,
            current_stop=1.09,
            take_profit=1.12,
            initial_quantity=0.01,
            remaining_quantity=0.01,
            highest_price=1.105,
            policy_json="{}",
            opened_at=trade.created_at,
        )
    )
    db.commit()


def test_settings_have_companion_defaults() -> None:
    defaults = Settings()
    assert defaults.ai_companion_enabled is False
    assert defaults.ai_companion_model == ""
    assert defaults.ai_companion_api_key == ""
    assert defaults.ai_companion_timeout_seconds == 20.0
    assert defaults.ai_companion_max_output_tokens == 600
    assert defaults.ai_companion_daily_messages_paper < defaults.ai_companion_daily_messages_trader
    assert defaults.ai_companion_daily_messages_trader < defaults.ai_companion_daily_messages_desk
    assert defaults.ai_companion_proactive_enabled is False


def test_tool_registry_is_read_only_and_matches_dispatch() -> None:
    service = AiCompanionService(settings())
    names = tool_names()
    assert names == tuple(spec.name for spec in COMPANION_TOOLS)
    assert set(names) == set(service._handlers)
    for spec in service.list_tools():
        assert spec.read_only is True
        assert spec.name.startswith(ALLOWED_TOOL_PREFIXES), spec.name
        for prefix in FORBIDDEN_TOOL_PREFIXES:
            assert not spec.name.startswith(prefix), spec.name
        assert spec.parameters["type"] == "object"


def test_tool_payload_has_provider_shape() -> None:
    service = AiCompanionService(settings())
    payload = service.tool_payload()
    assert payload and all(item["type"] == "function" for item in payload)
    assert all("name" in item["function"] and "parameters" in item["function"] for item in payload)


def test_context_package_is_json_safe_and_tenant_scoped() -> None:
    db = make_db()
    add_ledger(db, "tenant-a", scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    add_ledger(db, "tenant-b", scope_name="B-EURUSD", equity=999.0, start=1000.0)
    service = AiCompanionService(settings())

    package_a = service.context_package(db, scope("tenant-a"))
    package_b = service.context_package(db, scope("tenant-b"))
    json.dumps(package_a)  # must not raise

    assert package_a["account"]["equity"] == 1180.0
    assert package_a["account"]["day_pnl"] == -70.0
    assert package_b["account"]["equity"] == 999.0
    assert package_a["positions"] == []
    assert package_a["risk"]["used_pct_today"] == pytest.approx(70.0 / 1250.0 * 100.0)
    assert package_a["limits"]["plan"] == "PAPER"
    assert package_a["generated_at"] is not None


def test_context_package_missing_values_are_none_not_zero() -> None:
    db = make_db()
    package = AiCompanionService(settings()).context_package(db, scope("empty-tenant"))
    assert package["account"]["equity"] is None
    assert package["account"]["balance"] is None
    assert package["account"]["day_pnl"] is None
    assert package["account"]["source"] is None
    assert package["account"]["stale"] is True
    assert package["risk"]["used_pct_today"] is None
    assert package["macro"] is None
    assert package["signals"] == []
    assert package["limits"]["messages_left_today"] is None


def test_paper_only_account_is_not_stale() -> None:
    db = make_db()
    db.add(
        PaperAccount(
            tenant_id="tenant-a",
            strategy_config_id=1,
            label="Paper account",
            currency="USD",
            balance=1200.0,
            equity=1190.0,
            status="ACTIVE",
        )
    )
    db.commit()
    package = AiCompanionService(settings()).context_package(db, scope("tenant-a"))
    assert package["account"]["source"] == "paper_accounts"
    assert package["account"]["stale"] is False
    assert package["account"]["as_of"] is not None
    assert package["account"]["equity"] == 1190.0
    assert package["account"]["balance"] == 1200.0
    assert package["account"]["day_pnl"] is None

    # The account tool uses the same block, so it must agree.
    tool = AiCompanionService(settings()).run_tool(db, scope("tenant-a"), "get_account_summary")
    assert tool["stale"] is False
    assert tool["data"]["equity"] == 1190.0


def test_account_tool_does_not_rebuild_full_context(monkeypatch) -> None:
    db = make_db()
    add_ledger(db, "tenant-a", scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    service = AiCompanionService(settings())
    original = service.context_package
    calls = {"count": 0}

    def counting(*args, **kwargs):
        calls["count"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "context_package", counting)
    result = service.run_tool(db, scope("tenant-a"), "get_account_summary")
    assert result["data"]["equity"] == 1180.0
    assert calls["count"] == 0
    assert result["stale"] is False


def test_context_package_caps_positions() -> None:
    db = make_db()
    for index in range(7):
        add_position(db, "tenant-a", index)
    package = AiCompanionService(settings()).context_package(db, scope("tenant-a"))
    assert len(package["positions"]) == 5
    assert package["positions"][0]["stop"] is not None


def test_tools_are_scoped_and_return_uncertainty() -> None:
    db = make_db()
    add_position(db, "tenant-a", 0)
    service = AiCompanionService(settings())
    own = service.run_tool(db, scope("tenant-a"), "get_open_positions")
    other = service.run_tool(db, scope("tenant-b"), "get_open_positions")
    assert len(own["data"]) == 1
    assert other["data"] == []
    missing = service.run_tool(db, scope("tenant-a"), "explain_signal_rejection", {"symbol": "EURUSDz"})
    assert missing["error"] == "not_available"
    unknown = service.run_tool(db, scope("tenant-a"), "write_order")
    assert unknown["error"] == "unknown_tool"


def test_fake_fetcher_returns_an_answer_and_stores_it() -> None:
    captured: dict = {}

    async def fetcher(url, headers, payload):
        captured["payload"] = payload
        captured["headers"] = headers
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{"message": {"content": "Your stored equity is 1180."}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 12},
            },
            request=request,
        )

    db = make_db()
    apply_plan(db, "tenant-a", "TRADER")
    db.commit()
    add_ledger(db, "tenant-a", scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    service = AiCompanionService(settings(), fetcher=fetcher)

    reply = asyncio.run(service.ask(db, scope("tenant-a"), message="How much do I have?"))

    assert reply["answer"] == "Your stored equity is 1180."
    assert reply["tokens_in"] == 40 and reply["tokens_out"] == 12
    assert reply["conversation_id"]
    assert "account_risk_ledger" in reply["sources"]
    assert captured["payload"]["model"] == MODEL
    assert captured["payload"]["tools"]
    assert captured["headers"]["Authorization"] == f"Bearer {SECRET}"
    system_text = captured["payload"]["messages"][0]["content"]
    assert "Verified context" in system_text
    assert "You cannot trade" in system_text

    stored = service.list_messages(db, scope("tenant-a"), reply["conversation_id"])
    assert [row["role"] for row in stored] == ["user", "assistant"]
    assert stored[1]["content"] == reply["answer"]

    usage = service.usage_snapshot(db, scope("tenant-a"))
    assert usage["plan"] == "TRADER"
    assert usage["messages_today"] == 1
    assert usage["tokens_in_month"] == 40


def test_tool_loop_runs_requested_tool_and_stores_final_answer() -> None:
    requests_seen: list[dict] = []

    async def fetcher(url, headers, payload):
        requests_seen.append(payload)
        request = httpx.Request("POST", url)
        if len(requests_seen) == 1:
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_account_summary",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 5},
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{"message": {"content": "Your stored equity is 1180."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            },
            request=request,
        )

    db = make_db()
    add_ledger(db, "tenant-a", scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    service = AiCompanionService(settings(), fetcher=fetcher)
    reply = asyncio.run(service.ask(db, scope("tenant-a"), message="How much do I have?"))

    assert reply["answer"] == "Your stored equity is 1180."
    assert reply["tools_used"] == ["get_account_summary"]
    assert reply["tokens_in"] == 80 and reply["tokens_out"] == 15
    assert len(requests_seen) == 2

    second_messages = requests_seen[1]["messages"]
    assistant_turn = [m for m in second_messages if m.get("role") == "assistant" and m.get("tool_calls")]
    assert len(assistant_turn) == 1
    assert assistant_turn[0]["tool_calls"][0]["id"] == "call_1"
    tool_turns = [m for m in second_messages if m.get("role") == "tool"]
    assert len(tool_turns) == 1
    assert tool_turns[0]["tool_call_id"] == "call_1"
    tool_content = json.loads(tool_turns[0]["content"])
    assert tool_content["tool"] == "get_account_summary"
    assert tool_content["result"]["data"]["equity"] == 1180.0
    assert tool_content["result"]["stale"] is False

    stored = service.list_messages(db, scope("tenant-a"), reply["conversation_id"])
    assert [row["role"] for row in stored] == ["user", "assistant"]
    assert stored[1]["content"] == "Your stored equity is 1180."
    assistant_row = db.query(AiMessage).filter(AiMessage.role == "assistant").one()
    assert json.loads(assistant_row.tools_used_json) == ["get_account_summary"]
    assert assistant_row.tokens_in == 80 and assistant_row.tokens_out == 15
    usage = service.usage_snapshot(db, scope("tenant-a"))
    assert usage["messages_today"] == 1
    assert usage["tokens_in_month"] == 80


def test_tool_loop_rejects_unknown_tool_and_caps_rounds() -> None:
    requests_seen: list[dict] = []

    async def fetcher(url, headers, payload):
        requests_seen.append(payload)
        request = httpx.Request("POST", url)
        if payload.get("tools"):
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_bad",
                                        "type": "function",
                                        "function": {"name": "place_order", "arguments": "{}"},
                                    }
                                ],
                            }
                        }
                    ],
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={"model": MODEL, "choices": [{"message": {"content": "I can only explain data."}}]},
            request=request,
        )

    db = make_db()
    service = AiCompanionService(settings(), fetcher=fetcher)
    reply = asyncio.run(service.ask(db, scope("tenant-a"), message="Buy EURUSD"))

    assert reply["answer"] == "I can only explain data."
    assert reply["tools_used"] == []
    # Round 0 asks, rounds 1 and 2 get tools back, round 3 has no tools.
    assert len(requests_seen) == 4
    assert "tools" not in requests_seen[-1]
    bad_reply = next(
        m for m in requests_seen[1]["messages"] if m.get("role") == "tool"
    )
    assert json.loads(bad_reply["content"])["result"]["error"] == "unknown_tool"


def test_key_never_appears_in_reply_or_context() -> None:
    async def fetcher(url, headers, payload):
        request = httpx.Request("POST", url)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}]},
            request=request,
        )

    db = make_db()
    service = AiCompanionService(settings(), fetcher=fetcher)
    reply = asyncio.run(service.ask(db, scope("tenant-a"), message="Hello"))
    assert SECRET not in json.dumps(reply)
    assert SECRET not in json.dumps(service.context_package(db, scope("tenant-a")))
    assert AIClient.redact(f"key={SECRET}", SECRET) == "key=***"


def test_client_error_message_has_no_key() -> None:
    async def fetcher(url, headers, payload):
        request = httpx.Request("POST", url)
        return httpx.Response(500, request=request)

    client = AIClient(api_key=SECRET, model_id=MODEL, api_url=URL, fetcher=fetcher)
    with pytest.raises(AIClientError) as excinfo:
        asyncio.run(client.respond([{"role": "user", "content": "hi"}]))
    assert SECRET not in str(excinfo.value)


def test_companion_disabled_raises_unavailable() -> None:
    db = make_db()
    service = AiCompanionService(settings(ai_companion_enabled=False))
    with pytest.raises(AICompanionUnavailable):
        asyncio.run(service.ask(db, scope("tenant-a"), message="Hello"))


def test_conversation_store_is_tenant_scoped() -> None:
    db = make_db()
    service = AiCompanionService(settings())
    conversation = service.create_conversation(
        db, scope("tenant-a"), mode="education", personality="mentor", title="Risk basics"
    )
    service.append_message(db, scope("tenant-a"), conversation.id, role="user", content="What is 1R?")

    assert service.list_conversations(db, scope("tenant-a"))[0]["title"] == "Risk basics"
    assert service.list_conversations(db, scope("tenant-b")) == []
    assert service.get_conversation(db, scope("tenant-b"), conversation.id) is None
    assert service.list_messages(db, scope("tenant-b"), conversation.id) == []


def test_companion_tables_are_in_metadata_and_rls_manifest() -> None:
    for table in (
        "ai_conversations",
        "ai_messages",
        "ai_user_preferences",
        "ai_usage_records",
        "ai_learning_progress",
        "ai_quiz_results",
    ):
        assert Base.metadata.tables.get(table) is not None
        assert table in RLS_TENANT_TABLES


def test_migration_000050_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_ai_companion.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261226_000050_ai_companion")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {
        "ai_conversations",
        "ai_messages",
        "ai_user_preferences",
        "ai_usage_records",
        "ai_learning_progress",
        "ai_quiz_results",
    } <= tables
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == "20261226_000050_ai_companion"

    command.downgrade(config, "20261223_000049_mt5_profile_single_strategy")
    tables = set(inspect(engine).get_table_names())
    assert "ai_conversations" not in tables
    assert "ai_quiz_results" not in tables
    engine.dispose()
