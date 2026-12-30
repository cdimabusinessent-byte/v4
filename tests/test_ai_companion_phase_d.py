"""Phase D tests for the AI Companion (docs/AI_COMPANION_PLAN.md).

Covers: read tools wired to existing services, sources_json on replies, facts
and hypothetical labels in the prompt, daily performance with day P&L and
closed trades, ledger-exact risk numbers, missing data as unavailable, and the
tenant-scoped context endpoint.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import (
    AccountRiskLedger,
    AiMessage,
    AppUser,
    Base,
    PositionManagementState,
    TenantEntitlement,
    Trade,
)
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.ai_companion import (
    TOOL_LABELS,
    AiCompanionService,
    tool_names,
)
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"
MODEL = "test-model"
EMAIL_A = "phase-d-a@example.com"
EMAIL_B = "phase-d-b@example.com"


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
        "ai_companion_api_url": "https://api.example.com/v1/chat/completions",
        "ai_companion_api_key": "phase-d-secret",
    }
    values.update(overrides)
    return Settings(**values)


def scope(tenant_id: str = "tenant-a", user_id: int | None = 1) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=user_id)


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


def headers_for(app, db: Session, email: str) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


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
            consecutive_losses=1,
        )
    )
    db.commit()


def add_position(db: Session, tenant_id: str, symbol: str) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol=symbol,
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
            execution_symbol=symbol,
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
    return trade


def add_trade(
    db: Session,
    tenant_id: str,
    *,
    symbol: str,
    side: str,
    status: str = "FILLED",
    realized_pnl: float | None = None,
    created_at: datetime | None = None,
) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol=symbol,
        side=side,
        quantity=0.01,
        price=1.1,
        quote_amount=11.0,
        rsi_value=50.0,
        signal=side,
        status=status,
        realized_pnl=realized_pnl,
        created_at=created_at or datetime.now(UTC),
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


def test_reply_has_sources_json_and_prompt_labels_facts_and_hypotheticals() -> None:
    captured: dict = {}

    async def fetcher(url, headers, payload):
        captured["payload"] = payload
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{"message": {"content": "Beacon account data: equity 1180."}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
            request=httpx.Request("POST", url),
        )

    db = make_db()
    add_ledger(db, "tenant-a", scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    service = AiCompanionService(settings(), fetcher=fetcher)
    reply = asyncio.run(service.ask(db, scope("tenant-a"), message="How much do I have?"))

    assert reply["as_of"] is not None
    assert "T" in reply["as_of"]
    assert reply["sources"] == ["account_risk_ledger"]
    assert json.loads(reply["sources_json"]) == ["account_risk_ledger"]
    system_text = captured["payload"]["messages"][0]["content"]
    assert "Cite the as_of time" in system_text
    assert "hypothetical example" in system_text
    assert "Beacon account data" in system_text
    # The verified context carries the ledger timestamp that the answer cites.
    assert "account_risk_ledger" in system_text
    assert "as_of" in system_text

    assistant = db.scalar(select(AiMessage).where(AiMessage.role == "assistant"))
    assert assistant is not None
    assert assistant.sources_json == reply["sources_json"]


@dataclass
class BrokenTrading:
    async def build_snapshot_for_symbol(self, db, symbol):
        raise RuntimeError("market feed down")


def test_missing_data_is_unavailable_not_zero() -> None:
    db = make_db()
    service = AiCompanionService(settings())
    empty = scope("empty-tenant")

    package = asyncio.run(
        service.build_context(
            db, empty, symbol="EURUSDz", trading_service=BrokenTrading()
        )
    )
    assert package["account"]["equity"] is None
    assert package["account"]["balance"] is None
    assert package["market"]["available"] is False
    assert package["market"]["reason"] == "Market data is not available."
    assert package["market"]["as_of"] is None
    assert service.context_stale(package) is True

    result = asyncio.run(
        service._invoke_tool(
            db, empty, "get_market_snapshot", {"symbol": "EURUSDz"}, trading_service=None
        )
    )
    assert result["error"] == "not_available"
    assert result["data"] is None
    assert result["reason"] == "Market data service is not available."
    assert result["stale"] is True

    rejection = service.run_tool(db, empty, "explain_signal_rejection", {"symbol": "EURUSDz"})
    assert rejection["error"] == "not_available"


def test_daily_performance_returns_day_pnl_and_closed_trades() -> None:
    db = make_db()
    tenant = "tenant-a"
    add_ledger(db, tenant, scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    now = datetime.now(UTC)
    add_trade(db, tenant, symbol="EURUSDz", side="SELL", realized_pnl=25.0, created_at=now)
    add_trade(
        db,
        tenant,
        symbol="GBPUSDz",
        side="SELL",
        status="SIMULATED",
        realized_pnl=-10.0,
        created_at=now - timedelta(minutes=5),
    )
    add_trade(
        db,
        tenant,
        symbol="EURUSDz",
        side="SELL",
        realized_pnl=100.0,
        created_at=now - timedelta(days=2),
    )
    add_trade(db, tenant, symbol="EURUSDz", side="BUY", realized_pnl=15.0, created_at=now)
    add_trade(db, tenant, symbol="EURUSDz", side="BUY", created_at=now)

    service = AiCompanionService(settings())
    result = service.run_tool(db, scope(tenant), "get_daily_performance")
    data = result["data"]

    assert data["day"] == now.date().isoformat()
    assert data["day_pnl"] == pytest.approx(15.0)
    assert data["closed_trades"] == 2
    assert len(data["trades"]) == 2
    assert {row["realized_pnl"] for row in data["trades"]} == {25.0, -10.0}
    assert data["account"]["equity"] == 1180.0
    assert data["account"]["day_pnl"] == -70.0
    assert result["source"] == "trades"
    assert result["as_of"] is not None
    assert result["label"] == "Beacon account data"


def test_risk_answer_matches_ledger_numbers_exactly() -> None:
    db = make_db()
    tenant = "tenant-a"
    add_ledger(db, tenant, scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    service = AiCompanionService(settings())

    account = service.run_tool(db, scope(tenant), "get_account_summary")["data"]
    risk = service.run_tool(db, scope(tenant), "get_risk_capacity")["data"]
    package = service.context_package(db, scope(tenant))

    assert account["equity"] == 1180.0
    assert account["day_start_equity"] == 1250.0
    assert account["day_pnl"] == -70.0
    assert risk["used_pct_today"] == pytest.approx(70.0 / 1250.0 * 100.0)
    assert risk["daily_loss_limit_pct"] == settings().risk_daily_loss_limit_pct
    # No risk decision row exists, so no decision is claimed.
    assert risk["last_decision"] is None
    assert package["account"]["equity"] == account["equity"]
    assert package["account"]["day_pnl"] == account["day_pnl"]
    assert package["risk"]["used_pct_today"] == risk["used_pct_today"]
    assert package["risk"]["as_of"] is not None


def test_trade_history_and_market_snapshot_use_trading_service() -> None:
    db = make_db()
    tenant = "tenant-a"
    trade = add_trade(
        db, tenant, symbol="EURUSDz", side="SELL", realized_pnl=12.5,
        created_at=datetime.now(UTC),
    )

    class FakeTrades:
        def __init__(self) -> None:
            self.calls: list[tuple[int, str | None]] = []

        def list_recent_trades(self, db, limit=20, tenant_id=None):
            self.calls.append((limit, tenant_id))
            return [trade]

    fake_trades = FakeTrades()
    service = AiCompanionService(settings())
    history = service.run_tool(
        db,
        scope(tenant),
        "get_trade_history",
        {"limit": 3},
        trading_service=fake_trades,
    )
    assert fake_trades.calls == [(3, tenant)]
    assert history["data"][0]["id"] == trade.id
    assert history["source"] == "trades"

    class FakeMarket:
        def __init__(self) -> None:
            self.symbols: list[str] = []

        async def build_snapshot_for_symbol(self, db, symbol):
            self.symbols.append(symbol)
            return SimpleNamespace(
                signal_symbol=symbol,
                execution_symbol=symbol,
                market_data_symbol=symbol,
                latest_price=1.105,
                rsi=55.2,
                regime="trend",
                suggested_action="BUY",
                strategy_vote_action="BUY",
                confidence=0.72,
                signal_engine_direction="buy",
                signal_engine_confidence=0.65,
                macro_bias=0.1,
                macro_stale=False,
                macro_as_of="2026-12-26T09:00:00Z",
                macro_proxy="DXY",
                news_stand_aside=False,
                news_stand_aside_reason=None,
                strategy_session_allowed=True,
                pro_analysis_gate_reasons=["session ok"],
                last_candle_open_time=int(
                    datetime(2026, 12, 26, 10, 0, tzinfo=UTC).timestamp()
                ),
            )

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
                                        "id": "call_market",
                                        "type": "function",
                                        "function": {
                                            "name": "get_market_snapshot",
                                            "arguments": json.dumps({"symbol": "EURUSDz"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 5},
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [
                    {
                        "message": {
                            "content": "Market observation: price 1.105 at the cited as_of time."
                        }
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 8},
            },
            request=request,
        )

    fake_market = FakeMarket()
    service = AiCompanionService(settings(), fetcher=fetcher)
    reply = asyncio.run(
        service.ask(
            db,
            scope(tenant),
            message="What is the market doing?",
            trading_service=fake_market,
        )
    )
    assert fake_market.symbols == ["EURUSDz"]
    assert reply["tools_used"] == ["get_market_snapshot"]
    assert "market_snapshot" in reply["sources"]
    assert json.loads(reply["sources_json"]) == reply["sources"]
    tool_turns = [m for m in requests_seen[1]["messages"] if m.get("role") == "tool"]
    tool_content = json.loads(tool_turns[0]["content"])
    assert tool_content["result"]["data"]["price"] == 1.105
    assert tool_content["result"]["source"] == "market_snapshot"
    assert tool_content["result"]["label"] == "market observation"
    assert tool_content["result"]["as_of"] is not None
    assert tool_content["result"]["stale"] is False
    assert "get_market_snapshot" in tool_names()
    assert TOOL_LABELS["get_market_snapshot"] == "market observation"


def test_context_endpoint_is_tenant_scoped() -> None:
    db = make_db()
    tenant_a = register(db, EMAIL_A)
    tenant_b = register(db, EMAIL_B)
    set_plan(db, tenant_a, "TRADER")
    set_plan(db, tenant_b, "TRADER")
    add_ledger(db, tenant_a, scope_name="A-EURUSD", equity=1180.0, start=1250.0)
    add_ledger(db, tenant_b, scope_name="B-EURUSD", equity=999.0, start=1000.0)
    add_position(db, tenant_a, "EURUSD1z")
    add_position(db, tenant_b, "EURUSD2z")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers_a = headers_for(app, db, EMAIL_A)
        response = client.get("/api/companion/context", headers=headers_a)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["schema_version"] == "1.0"
        assert body["as_of"] is not None
        assert "stale" in body
        assert body["account"]["equity"] == 1180.0
        assert body["risk"]["used_pct_today"] == pytest.approx(70.0 / 1250.0 * 100.0)
        assert [row["symbol"] for row in body["positions"]] == ["EURUSD1z"]
        assert "EURUSD2z" not in response.text
        assert "EURUSD2z" not in json.dumps(body)
        assert "999.0" not in response.text

        headers_b = headers_for(app, db, EMAIL_B)
        response_b = client.get("/api/companion/context", headers=headers_b)
        assert response_b.status_code == 200, response_b.text
        body_b = response_b.json()
        assert body_b["account"]["equity"] == 999.0
        assert [row["symbol"] for row in body_b["positions"]] == ["EURUSD2z"]
        assert "EURUSD1z" not in response_b.text
        assert "1180.0" not in response_b.text


def test_context_endpoint_requires_the_plan() -> None:
    db = make_db()
    tenant = register(db, EMAIL_A)
    # A stored snapshot without ai.companion stays locked.
    row = db.get(TenantEntitlement, tenant)
    assert row is not None
    row.features_json = json.dumps(["exec.paper"])
    db.add(row)
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        response = client.get("/api/companion/context", headers=headers)
    assert response.status_code == 402, response.text
    assert response.json()["feature"] == "ai.companion"
