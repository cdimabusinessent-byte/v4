"""P0.3-P0.6 negative tests for tenant isolation.

Every test here has two tenants and asserts that tenant A cannot read or
mutate tenant B's state. These are the regression tests that the 2026-12-08
runtime probes were missing.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db, get_trading_service
from app.models import Base, ExecutionRequest, OperationalEvent, TenantMembership, TenantRuntimeState, Trade
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.binance import SymbolRules
from app.services.position_management import ManagementAction, PositionManagementService
from app.services.trade_accounting import TradeAccountingService
from app.services.trading import MarketSnapshot, TradingService
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(auth: MobileAuthService, db: Session, email: str) -> dict:
    return auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )


def _headers(registered: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {registered['session']['token']}"}


def _trade(tenant_id: str, symbol: str, broker_ticket: str, status: str = "FILLED") -> Trade:
    return Trade(
        tenant_id=tenant_id,
        symbol=symbol,
        signal_symbol=symbol,
        execution_symbol=symbol,
        side="BUY",
        quantity=0.1,
        price=100.0,
        quote_amount=10.0,
        rsi_value=50.0,
        signal="BUY",
        status=status,
        broker_position_id=broker_ticket,
        entry_stop_loss=95.0,
        entry_take_profit=115.0,
        is_dry_run=True,
        created_at=datetime.now(UTC),
    )


def _two_tenant_app() -> tuple[Session, object, MobileAuthService, dict, dict, object, object]:
    db, _ = _database()
    auth = MobileAuthService()
    alice_registered = _register(auth, db, "alice@example.com")
    bob_registered = _register(auth, db, "bob@example.com")
    alice = auth.get_session_context(db, alice_registered["session"]["token"])["principal"]
    bob = auth.get_session_context(db, bob_registered["session"]["token"])["principal"]
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    return db, app, auth, alice_registered, bob_registered, alice, bob


def test_execution_journal_is_tenant_scoped() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    db.add(_trade(alice.tenant_id, "EURUSD", "A-1"))
    db.add(_trade(bob.tenant_id, "GBPUSD", "B-1"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        alice_journal = client.get("/api/journal/executions", headers=_headers(alice_registered))
        bob_journal = client.get("/api/journal/executions", headers=_headers(bob_registered))

        assert alice_journal.status_code == 200
        assert [item["symbol"] for item in alice_journal.json()["items"]] == ["EURUSD"]
        assert bob_journal.status_code == 200
        assert [item["symbol"] for item in bob_journal.json()["items"]] == ["GBPUSD"]
    db.close()


def test_operations_events_are_created_and_resolved_inside_the_tenant() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        alice_event = client.post(
            "/api/operations/events",
            headers=_headers(alice_registered),
            json={"category": "SECURITY", "severity": "WARNING", "message": "alice event"},
        )
        bob_event = client.post(
            "/api/operations/events",
            headers=_headers(bob_registered),
            json={"category": "SECURITY", "severity": "INFO", "message": "bob event"},
        )
        assert alice_event.status_code == 200
        assert alice_event.json()["tenant_id"] == alice.tenant_id
        assert bob_event.status_code == 200
        assert bob_event.json()["tenant_id"] == bob.tenant_id

        alice_list = client.get("/api/operations/events", headers=_headers(alice_registered))
        bob_list = client.get("/api/operations/events", headers=_headers(bob_registered))
        assert [item["message"] for item in alice_list.json()["items"]] == ["alice event"]
        assert [item["message"] for item in bob_list.json()["items"]] == ["bob event"]

        foreign_resolve = client.post(
            f"/api/operations/events/{bob_event.json()['id']}/resolve",
            headers=_headers(alice_registered),
        )
        assert foreign_resolve.status_code == 404

    row = db.get(OperationalEvent, bob_event.json()["id"])
    assert row is not None and row.status == "OPEN"
    db.close()


def test_position_management_route_rejects_foreign_broker_tickets() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    service = PositionManagementService()

    alice_trade = _trade(alice.tenant_id, "EURUSD", "A-1")
    bob_trade = _trade(bob.tenant_id, "EURUSD", "B-1")
    db.add_all([alice_trade, bob_trade])
    db.commit()
    db.refresh(alice_trade)
    db.refresh(bob_trade)
    service.register_entry(db, alice_trade)
    service.register_entry(db, bob_trade)

    seen_scopes: list[str] = []

    class FakeTradingService:
        async def manage_open_positions(self, session, scope, **kwargs):
            seen_scopes.append(scope.tenant_id)
            return []

    app.dependency_overrides[get_trading_service] = lambda: FakeTradingService()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        own_scope = client.post(
            "/api/positions/manage",
            headers=_headers(alice_registered),
            json={"broker_tickets": ["A-1"], "reason": "manage own position"},
        )
        assert own_scope.status_code == 200, own_scope.text
        assert seen_scopes == [alice.tenant_id]

        foreign_ticket = client.post(
            "/api/positions/manage",
            headers=_headers(alice_registered),
            json={"broker_tickets": ["B-1"], "reason": "attempt foreign position"},
        )
        assert foreign_ticket.status_code == 409
        assert "scope changed" in foreign_ticket.json()["detail"].lower()

        mixed = client.post(
            "/api/positions/manage",
            headers=_headers(alice_registered),
            json={"broker_tickets": ["A-1", "B-1"], "reason": "attempt mixed scope"},
        )
        assert mixed.status_code == 409
    assert seen_scopes == [alice.tenant_id]
    db.close()


def test_position_management_service_refuses_cross_tenant_actions() -> None:
    db, _, _, _, _, alice, bob = _two_tenant_app()
    service = PositionManagementService()

    alice_trade = _trade(alice.tenant_id, "EURUSD", "A-1", status="QUEUED")
    bob_trade = _trade(bob.tenant_id, "EURUSD", "B-1")
    db.add_all([alice_trade, bob_trade])
    db.commit()
    db.refresh(alice_trade)
    db.refresh(bob_trade)
    alice_state = service.register_entry(db, alice_trade)
    bob_state = service.register_entry(db, bob_trade)
    assert alice_state.tenant_id == alice.tenant_id

    # Tenant B cannot activate or apply tenant A's state.
    service.activate(db, alice_trade.id, tenant_id=bob.tenant_id)
    db.refresh(alice_state)
    assert alice_state.stage == "PENDING_ENTRY"

    action = ManagementAction(
        action="BREAK_EVEN",
        state_id=bob_state.id,
        expected_version=bob_state.version,
        new_stop=bob_state.entry_price,
        reason="cross-tenant probe",
    )
    try:
        service.apply(db, action, bob_state.entry_price, tenant_id=alice.tenant_id)
    except ValueError as exc:
        assert "no longer exists" in str(exc)
    else:
        raise AssertionError("cross-tenant position action was applied")

    # Closing tenant B's symbol must not close tenant A's state.
    service.close_symbol(db, "EURUSD", bob.tenant_id)
    db.refresh(alice_state)
    db.refresh(bob_state)
    assert alice_state.stage == "PENDING_ENTRY"
    assert bob_state.stage == "CLOSED"
    db.close()


def test_emergency_stop_halt_is_tenant_scoped_over_http() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        halted = client.post(
            "/api/risk/emergency-stop",
            headers=_headers(alice_registered),
            json={"enabled": True, "reason": "alice incident"},
        )
        assert halted.status_code == 200
        assert halted.json()["state"]["tenant_id"] == alice.tenant_id
        assert halted.json()["state"]["enabled"] is True

        alice_state = client.get("/api/risk/emergency-stop", headers=_headers(alice_registered))
        bob_state = client.get("/api/risk/emergency-stop", headers=_headers(bob_registered))
        assert alice_state.status_code == 200 and alice_state.json()["state"]["enabled"] is True
        assert bob_state.status_code == 200 and bob_state.json()["state"]["enabled"] is False
        assert bob_state.json()["state"]["tenant_id"] == bob.tenant_id
    db.close()


def test_deactivated_membership_invalidates_the_session() -> None:
    db, app, auth, alice_registered, _, alice, _ = _two_tenant_app()
    db.add(_trade(alice.tenant_id, "EURUSD", "A-1"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        assert client.get("/api/journal/executions", headers=_headers(alice_registered)).status_code == 200

        membership = db.scalar(
            select(TenantMembership).where(
                TenantMembership.tenant_id == alice.tenant_id,
                TenantMembership.role == "OWNER",
            )
        )
        assert membership is not None
        membership.status = "DISABLED"
        db.add(membership)
        db.commit()

        denied = client.get("/api/journal/executions", headers=_headers(alice_registered))
        assert denied.status_code == 401
        assert "session" in denied.json()["detail"].lower()
    db.close()


def test_execution_requests_cooldown_and_pending_checks_are_tenant_scoped() -> None:
    db, _ = _database()
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        trade_amount_usdt=50,
        dry_run=True,
        risk_min_seconds_between_trades=600,
    )
    service = TradingService(settings)
    snapshot = MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDm",
        market_data_provider="binance",
        latest_price=85.0,
        rsi=25.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=SymbolRules(
            symbol="BTCUSDm",
            base_asset="BTC",
            quote_asset="USD",
            step_size=Decimal("0.01"),
            min_qty=Decimal("0.01"),
            min_notional=Decimal("0"),
        ),
    )
    account_scope = service._current_execution_account_scope()

    service._register_execution_request(
        db,
        snapshot,
        action="BUY",
        account_scope=account_scope,
        idempotency_key="tenant-a:shared-key",
        client_order_id="tenant-a-order",
        tenant_id="tenant-a",
    )
    db.add(_trade("tenant-a", "BTCUSDm", "A-1"))
    db.commit()

    blocked_a = asyncio.run(service._execution_block_reason(db, snapshot, scope=TenantScope(tenant_id="tenant-a")))
    unblocked_b = asyncio.run(service._execution_block_reason(db, snapshot, scope=TenantScope(tenant_id="tenant-b")))
    assert blocked_a is not None and "pending request" in blocked_a.lower()
    assert unblocked_b is None

    service._register_execution_request(
        db,
        snapshot,
        action="BUY",
        account_scope=account_scope,
        idempotency_key="tenant-b:shared-key",
        client_order_id="tenant-b-order",
        tenant_id="tenant-b",
    )
    rows = db.scalars(select(ExecutionRequest).order_by(ExecutionRequest.id.asc())).all()
    assert [(row.tenant_id, row.client_order_id) for row in rows] == [
        ("tenant-a", "tenant-a-order"),
        ("tenant-b", "tenant-b-order"),
    ]
    db.close()


def test_runtime_emergency_halt_blocks_entries_for_its_tenant_only() -> None:
    db, _ = _database()
    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        market_data_provider="binance",
        trade_amount_usdt=50,
        dry_run=True,
    )
    service = TradingService(settings)
    db.add(
        TenantRuntimeState(
            tenant_id="tenant-a",
            auto_trading_enabled=False,
            emergency_halt_enabled=True,
            selected_symbols_json="[]",
            symbol_volumes_json="{}",
            version=1,
        )
    )
    db.commit()

    assert asyncio.run(
        service._evaluate_execution_block_reason(
            db, _buy_snapshot(), scope=TenantScope(tenant_id="tenant-a")
        )
    ) == "Risk block: tenant runtime emergency halt is active."
    assert asyncio.run(
        service._evaluate_execution_block_reason(
            db, _buy_snapshot(), scope=TenantScope(tenant_id="tenant-b")
        )
    ) is None
    db.close()


def _buy_snapshot() -> MarketSnapshot:
    return MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDm",
        market_data_provider="binance",
        latest_price=85.0,
        rsi=25.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=SymbolRules(
            symbol="BTCUSDm",
            base_asset="BTC",
            quote_asset="USD",
            step_size=Decimal("0.01"),
            min_qty=Decimal("0.01"),
            min_notional=Decimal("0"),
        ),
    )


def test_trade_accounting_does_not_consume_another_tenants_lots() -> None:
    db, _, _, _, _, alice, bob = _two_tenant_app()
    bob_entry = _trade(bob.tenant_id, "EURUSD", "B-1")
    bob_entry.price = 200.0
    bob_entry.quote_amount = 20.0
    db.add(bob_entry)
    db.commit()

    alice_pnl, alice_pct = TradeAccountingService.realized_pnl_for_sell(
        db,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        sell_quantity=0.1,
        sell_quote_amount=11.0,
        sell_fee_amount=0.0,
        tenant_id=alice.tenant_id,
    )
    assert (alice_pnl, alice_pct) == (None, None)

    bob_pnl, bob_pct = TradeAccountingService.realized_pnl_for_sell(
        db,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        sell_quantity=0.1,
        sell_quote_amount=22.0,
        sell_fee_amount=0.0,
        tenant_id=bob.tenant_id,
    )
    assert bob_pnl == 2.0 and bob_pct == 10.0
    db.close()
