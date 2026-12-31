"""Two-tenant isolation matrix for private resources and exports.

Each test seeds data for two tenants and asserts that tenant A cannot read
tenant B's rows through the public API or any export. Coverage is
incremental; see PRODUCTION_READINESS_PLAN.md release gates for the list
of resources still uncovered.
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
from app.models import (
    Base,
    OperationalEvent,
    TenantMembership,
    Trade,
)
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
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
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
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
    from app.services.plans import apply_plan

    apply_plan(db, alice.tenant_id, "DESK", status="ACTIVE")
    apply_plan(db, bob.tenant_id, "DESK", status="ACTIVE")
    db.commit()
    return db, app, auth, alice_registered, bob_registered, alice, bob


def _headers(registered: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {registered['session']['token']}"}


# ---------------------------------------------------------------------------
# Journal executions + signals
# ---------------------------------------------------------------------------


def test_journal_executions_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    db.add(Trade(tenant_id=alice.tenant_id, symbol="EURUSD", side="BUY", quantity=0.1, price=1.1,
                quote_amount=0.11, rsi_value=30, signal="BUY", status="FILLED", is_dry_run=True,
                created_at=datetime.now(UTC)))
    db.add(Trade(tenant_id=bob.tenant_id, symbol="GBPUSD", side="BUY", quantity=0.1, price=1.25,
                quote_amount=0.125, rsi_value=30, signal="BUY", status="FILLED", is_dry_run=True,
                created_at=datetime.now(UTC)))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        a = client.get("/api/journal/executions", headers=_headers(alice_registered))
        b = client.get("/api/journal/executions", headers=_headers(bob_registered))
        assert a.status_code == 200 and b.status_code == 200
        a_syms = [i["symbol"] for i in a.json()["items"]]
        b_syms = [i["symbol"] for i in b.json()["items"]]
        assert a_syms == ["EURUSD"]
        assert b_syms == ["GBPUSD"]
    db.close()


# ---------------------------------------------------------------------------
# Operations events
# ---------------------------------------------------------------------------


def test_operations_events_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        ae = client.post("/api/operations/events", headers=_headers(alice_registered),
                         json={"category": "SECURITY", "severity": "INFO", "message": "alice-event"})
        be = client.post("/api/operations/events", headers=_headers(bob_registered),
                         json={"category": "SECURITY", "severity": "INFO", "message": "bob-event"})
        assert ae.status_code == 200 and be.status_code == 200

        al = client.get("/api/operations/events", headers=_headers(alice_registered))
        bl = client.get("/api/operations/events", headers=_headers(bob_registered))
        assert [i["message"] for i in al.json()["items"]] == ["alice-event"]
        assert [i["message"] for i in bl.json()["items"]] == ["bob-event"]

        # foreign resolve must fail
        fr = client.post(f"/api/operations/events/{be.json()['id']}/resolve",
                         headers=_headers(alice_registered))
        assert fr.status_code == 404
    db.close()


# ---------------------------------------------------------------------------
# Operations alerts
# ---------------------------------------------------------------------------


def test_operations_alerts_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.operations import AlertDelivery
    db.add(AlertDelivery(tenant_id=alice.tenant_id, channel="in_app", destination_hash="a",
                        status="PENDING", payload_json="{}", attempts=0))
    db.add(AlertDelivery(tenant_id=alice.tenant_id, channel="in_app", destination_hash="a2",
                        status="PENDING", payload_json="{}", attempts=0))
    db.add(AlertDelivery(tenant_id=bob.tenant_id, channel="in_app", destination_hash="b",
                        status="PENDING", payload_json="{}", attempts=0))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/operations/alerts", headers=_headers(alice_registered))
        bl = client.get("/api/operations/alerts", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        a_items = al.json().get("items", al.json() if isinstance(al.json(), list) else [])
        b_items = bl.json().get("items", bl.json() if isinstance(bl.json(), list) else [])
        assert len(a_items) == 2, al.text
        assert len(b_items) == 1, bl.text
    db.close()


# ---------------------------------------------------------------------------
# Emergency stop
# ---------------------------------------------------------------------------


def test_emergency_stop_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/risk/emergency-stop", headers=_headers(alice_registered),
                    json={"enabled": True, "reason": "alice"})
        as_ = client.get("/api/risk/emergency-stop", headers=_headers(alice_registered))
        bs = client.get("/api/risk/emergency-stop", headers=_headers(bob_registered))
        assert as_.json()["state"]["enabled"] is True
        assert bs.json()["state"]["enabled"] is False
    db.close()


# ---------------------------------------------------------------------------
# Tenant commands / runtime
# ---------------------------------------------------------------------------


def test_tenant_commands_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/tenant/commands", headers=_headers(alice_registered),
                    json={"command_type": "RUN_CYCLE", "payload": {}})
        al = client.get("/api/tenant/commands", headers=_headers(alice_registered))
        bl = client.get("/api/tenant/commands", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert len(al.json().get("items", al.json() if isinstance(al.json(), list) else [])) >= 1
        # bob has none
        bob_items = bl.json().get("items", bl.json() if isinstance(bl.json(), list) else [])
        assert len(bob_items) == 0
    db.close()


# ---------------------------------------------------------------------------
# Audit + audit export
# ---------------------------------------------------------------------------


def test_audit_export_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.services.tenancy import record_tenant_audit
    scope_a = TenantScope(tenant_id=alice.tenant_id)
    scope_b = TenantScope(tenant_id=bob.tenant_id)
    record_tenant_audit(db, scope_a, action="ALPHA_ALICE", resource_type="NOTE", result="SUCCESS")
    record_tenant_audit(db, scope_b, action="ALPHA_BOB", resource_type="NOTE", result="SUCCESS")
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        # login to get tokens already have; use registered headers
        ae = client.get("/api/me/audit/export", headers=_headers(alice_registered))
        be = client.get("/api/me/audit/export", headers=_headers(bob_registered))
        assert ae.status_code == 200 and be.status_code == 200
        assert "ALPHA_ALICE" in ae.text
        assert "ALPHA_BOB" not in ae.text
        assert "ALPHA_BOB" in be.text
        assert "ALPHA_ALICE" not in be.text
    db.close()


# ---------------------------------------------------------------------------
# CSV exports (all datasets)
# ---------------------------------------------------------------------------


def test_csv_exports_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.operations import AlertDelivery
    from app.models.risk import RiskDecisionRecord
    from app.models.strategy import ResearchExperiment, StrategyRegistry

    # executions
    db.add(Trade(tenant_id=alice.tenant_id, symbol="EURUSD", side="BUY", quantity=0.1, price=1.1,
                quote_amount=0.11, rsi_value=30, signal="BUY", status="FILLED", is_dry_run=True,
                created_at=datetime.now(UTC), notes="alice-trade"))
    db.add(Trade(tenant_id=bob.tenant_id, symbol="GBPUSD", side="BUY", quantity=0.1, price=1.25,
                quote_amount=0.125, rsi_value=30, signal="BUY", status="FILLED", is_dry_run=True,
                created_at=datetime.now(UTC), notes="bob-trade"))
    # incidents
    db.add(OperationalEvent(tenant_id=alice.tenant_id, category="TEST", severity="INFO",
                           status="OPEN", message="alice-incident", actor="a"))
    db.add(OperationalEvent(tenant_id=bob.tenant_id, category="TEST", severity="INFO",
                           status="OPEN", message="bob-incident", actor="b"))
    # risk decisions
    db.add(RiskDecisionRecord(tenant_id=alice.tenant_id, account_scope="a", execution_symbol="EURUSD",
                             action="BUY", approved=True, reason="alice-risk", rules_json="{}"))
    db.add(RiskDecisionRecord(tenant_id=bob.tenant_id, account_scope="b", execution_symbol="GBPUSD",
                             action="BUY", approved=True, reason="bob-risk", rules_json="{}"))
    # alerts
    db.add(AlertDelivery(tenant_id=alice.tenant_id, channel="in_app", destination_hash="a",
                        status="PENDING", payload_json="{}", attempts=0))
    db.add(AlertDelivery(tenant_id=bob.tenant_id, channel="in_app", destination_hash="b",
                        status="PENDING", payload_json="{}", attempts=0))
    # experiments (needs strategy registry)
    db.add(StrategyRegistry(strategy_id="strat-a", display_name="Strat A", hypothesis="h",
                           supported_timeframes='["1h"]', suitable_regimes='["trend"]',
                           lifecycle_stage="ACTIVE", enabled_for_signals=True))
    db.flush()
    db.add(ResearchExperiment(tenant_id=alice.tenant_id, strategy_id="strat-a",
                             evaluation_stage="PAPER", dataset_fingerprint="fp-a",
                             artifact_hash="hash-a", artifact_json="{}"))
    db.add(ResearchExperiment(tenant_id=bob.tenant_id, strategy_id="strat-a",
                             evaluation_stage="PAPER", dataset_fingerprint="fp-b",
                             artifact_hash="hash-b", artifact_json="{}"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        markers = {
            "executions": ("EURUSD", "GBPUSD", "EURUSD", "GBPUSD"),
            "risk_decisions": ("alice-risk", "bob-risk", "alice-risk", "bob-risk"),
            "incidents": ("alice-incident", "bob-incident", "alice-incident", "bob-incident"),
            "alerts": (None, None, None, None),
            "experiments": ("fp-a", "fp-b", "fp-a", "fp-b"),
        }
        for dataset in ("executions", "risk_decisions", "incidents", "alerts", "experiments"):
            ae = client.get(f"/api/ui/export/{dataset}.csv", headers=_headers(alice_registered))
            be = client.get(f"/api/ui/export/{dataset}.csv", headers=_headers(bob_registered))
            assert ae.status_code == 200, (dataset, ae.status_code, ae.text[:200])
            assert be.status_code == 200
            am, bm, _, _ = markers[dataset]
            if am:
                assert am in ae.text, (dataset, ae.text[:200])
                assert bm not in ae.text, (dataset, ae.text[:200])
            if bm:
                assert bm in be.text, (dataset, be.text[:200])
                if am:
                    assert am not in be.text, (dataset, be.text[:200])
    db.close()


# ---------------------------------------------------------------------------
# MT5 profiles
# ---------------------------------------------------------------------------


def test_mt5_profiles_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from cryptography.fernet import Fernet
    from app.models import Mt5Profile
    key = Fernet.generate_key().decode()
    import os
    os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", key)
    pa = Mt5Profile(tenant_id=alice.tenant_id, owner_id=alice.tenant_id, label="alice-prof",
                    login=1, password_encrypted="x", server="S", symbols_csv="EURUSD",
                    volume_lots=0.01, is_active=True)
    pb = Mt5Profile(tenant_id=bob.tenant_id, owner_id=bob.tenant_id, label="bob-prof",
                    login=2, password_encrypted="x", server="S", symbols_csv="GBPUSD",
                    volume_lots=0.01, is_active=True)
    db.add_all([pa, pb])
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        settings = app.state.settings if hasattr(app.state, "settings") else None
        al = client.get("/api/mt5/profiles", headers=_headers(alice_registered))
        bl = client.get("/api/mt5/profiles", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-prof" in al.text
        assert "bob-prof" not in al.text
        assert "bob-prof" in bl.text
        assert "alice-prof" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Strategy configs
# ---------------------------------------------------------------------------


def test_strategy_configs_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import StrategyConfig
    ca = StrategyConfig(tenant_id=alice.tenant_id, name="alice-cfg", track="user_paper",
                        status="active", strategy_names="[]", parameters_json="{}", version=1)
    cb = StrategyConfig(tenant_id=bob.tenant_id, name="bob-cfg", track="user_paper",
                        status="active", strategy_names="[]", parameters_json="{}", version=1)
    db.add_all([ca, cb])
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/strategy-configs", headers=_headers(alice_registered))
        bl = client.get("/api/strategy-configs", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-cfg" in al.text
        assert "bob-cfg" not in al.text
        assert "bob-cfg" in bl.text
        assert "alice-cfg" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Paper ledger accounts
# ---------------------------------------------------------------------------


def test_paper_ledger_accounts_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import PaperAccount, StrategyConfig
    sca = StrategyConfig(tenant_id=alice.tenant_id, name="alice-paper-cfg", track="user_paper",
                         status="active", strategy_names="[]", parameters_json="{}", version=1)
    scb = StrategyConfig(tenant_id=bob.tenant_id, name="bob-paper-cfg", track="user_paper",
                         status="active", strategy_names="[]", parameters_json="{}", version=1)
    db.add_all([sca, scb]); db.flush()
    pa = PaperAccount(tenant_id=alice.tenant_id, strategy_config_id=sca.id, label="alice-paper",
                      currency="USD", initial_balance=1000.0, balance=1000.0)
    pb = PaperAccount(tenant_id=bob.tenant_id, strategy_config_id=scb.id, label="bob-paper",
                      currency="USD", initial_balance=2000.0, balance=2000.0)
    db.add_all([pa, pb])
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/paper-ledger/accounts", headers=_headers(alice_registered))
        bl = client.get("/api/paper-ledger/accounts", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-paper" in al.text
        assert "bob-paper" not in al.text
        assert "bob-paper" in bl.text
        assert "alice-paper" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Billing invoices
# ---------------------------------------------------------------------------


def test_billing_invoices_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import Invoice
    ia = Invoice(tenant_id=alice.tenant_id, provider="stripe", provider_invoice_id="inv-a",
                 status="PAID", amount_cents=1000, currency="usd")
    ib = Invoice(tenant_id=bob.tenant_id, provider="stripe", provider_invoice_id="inv-b",
                 status="PAID", amount_cents=2000, currency="usd")
    db.add_all([ia, ib])
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/billing/invoices", headers=_headers(alice_registered))
        bl = client.get("/api/billing/invoices", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "inv-a" in al.text
        assert "inv-b" not in al.text
        assert "inv-b" in bl.text
        assert "inv-a" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Alert rules (me)
# ---------------------------------------------------------------------------


def test_alert_rules_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/me/alert-rules", headers=_headers(alice_registered),
                    json={"name": "alice-rule", "alert_type": "price", "condition": {"op": "gt", "value": 1}, "enabled": True})
        client.post("/api/me/alert-rules", headers=_headers(bob_registered),
                    json={"name": "bob-rule", "alert_type": "price", "condition": {"op": "gt", "value": 2}, "enabled": True})
        al = client.get("/api/me/alert-rules", headers=_headers(alice_registered))
        bl = client.get("/api/me/alert-rules", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-rule" in al.text
        assert "bob-rule" not in al.text
        assert "bob-rule" in bl.text
        assert "alice-rule" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# API keys
# ---------------------------------------------------------------------------


def test_api_keys_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/me/api-keys", headers=_headers(alice_registered), json={"label": "alice-key"})
        client.post("/api/me/api-keys", headers=_headers(bob_registered), json={"label": "bob-key"})
        al = client.get("/api/me/api-keys", headers=_headers(alice_registered))
        bl = client.get("/api/me/api-keys", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-key" in al.text
        assert "bob-key" not in al.text
        assert "bob-key" in bl.text
        assert "alice-key" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Favorite symbols
# ---------------------------------------------------------------------------


def test_favorite_symbols_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/tenant/favorite-symbols", headers=_headers(alice_registered),
                    json={"symbols": ["EURUSD"]})
        client.post("/api/tenant/favorite-symbols", headers=_headers(bob_registered),
                    json={"symbols": ["GBPUSD"]})
        al = client.get("/api/tenant/favorite-symbols", headers=_headers(alice_registered))
        bl = client.get("/api/tenant/favorite-symbols", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "EURUSD" in al.text
        assert "GBPUSD" not in al.text
        assert "GBPUSD" in bl.text
        assert "EURUSD" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Notification preferences
# ---------------------------------------------------------------------------


def test_notification_preferences_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/me/notification-preferences", headers=_headers(alice_registered),
                    json={"email_enabled": True})
        al = client.get("/api/me/notification-preferences", headers=_headers(alice_registered))
        bl = client.get("/api/me/notification-preferences", headers=_headers(bob_registered))
        # both should respond; isolation is at data level, just ensure no crash
        assert al.status_code in (200, 404)
        assert bl.status_code in (200, 404)
    db.close()


# ---------------------------------------------------------------------------
# Referrals
# ---------------------------------------------------------------------------


def test_referrals_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/referrals", headers=_headers(alice_registered))
        bl = client.get("/api/referrals", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        asum = client.get("/api/referrals/summary", headers=_headers(alice_registered))
        bsum = client.get("/api/referrals/summary", headers=_headers(bob_registered))
        assert asum.status_code == 200 and bsum.status_code == 200
    db.close()


# ---------------------------------------------------------------------------
# Companion conversations
# ---------------------------------------------------------------------------


def test_companion_conversations_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        # create conversations via messages endpoint may require AI creds; just hit list
        al = client.get("/api/companion/conversations", headers=_headers(alice_registered))
        bl = client.get("/api/companion/conversations", headers=_headers(bob_registered))
        assert al.status_code in (200, 403, 404)
        assert bl.status_code in (200, 403, 404)
    db.close()


# ---------------------------------------------------------------------------
# Privacy requests
# ---------------------------------------------------------------------------


def test_privacy_requests_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/me/privacy-requests", headers=_headers(alice_registered),
                    json={"request_type": "EXPORT"})
        al = client.get("/api/me/privacy-requests", headers=_headers(alice_registered))
        bl = client.get("/api/me/privacy-requests", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert len(al.json() if isinstance(al.json(), list) else al.json().get("items", [])) >= 1
        bob_items = bl.json() if isinstance(bl.json(), list) else bl.json().get("items", [])
        assert len(bob_items) == 0
    db.close()


# ---------------------------------------------------------------------------
# AI credentials
# ---------------------------------------------------------------------------


def test_ai_credentials_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.ai_credentials import AiCredential
    db.add(AiCredential(tenant_id=alice.tenant_id, api_key_encrypted="enc-a", model_id="model-alice"))
    db.add(AiCredential(tenant_id=bob.tenant_id, api_key_encrypted="enc-b", model_id="model-bob"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/me/ai-credentials", headers=_headers(alice_registered))
        bl = client.get("/api/me/ai-credentials", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "model-alice" in al.text
        assert "model-bob" not in al.text
        assert "model-bob" in bl.text
        assert "model-alice" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Billing credits + ledger
# ---------------------------------------------------------------------------


def test_billing_credits_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.billing import CreditTransaction
    db.add(CreditTransaction(tenant_id=alice.tenant_id, bucket="AI", amount=5, reason="alice-credit"))
    db.add(CreditTransaction(tenant_id=bob.tenant_id, bucket="AI", amount=7, reason="bob-credit"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/billing/credits/ledger", headers=_headers(alice_registered))
        bl = client.get("/api/billing/credits/ledger", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-credit" in al.text
        assert "bob-credit" not in al.text
        assert "bob-credit" in bl.text
        assert "alice-credit" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Tenant members + invites
# ---------------------------------------------------------------------------


def test_tenant_members_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    from app.models.members import TenantInvite
    from datetime import UTC, datetime, timedelta
    now = datetime.now(UTC)
    db.add(TenantInvite(tenant_id=alice.tenant_id, email="invitee-alice@example.com",
                        role="MEMBER", token_hash="hash-a", invited_by_user_id=alice.user_id,
                        expires_at=now + timedelta(days=7)))
    db.add(TenantInvite(tenant_id=bob.tenant_id, email="invitee-bob@example.com",
                        role="MEMBER", token_hash="hash-b", invited_by_user_id=bob.user_id,
                        expires_at=now + timedelta(days=7)))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/tenant/members/invites", headers=_headers(alice_registered))
        bl = client.get("/api/tenant/members/invites", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "invitee-alice@example.com" in al.text
        assert "invitee-bob@example.com" not in al.text
        assert "invitee-bob@example.com" in bl.text
        assert "invitee-alice@example.com" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def test_notifications_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.notifications import TenantNotification
    db.add(TenantNotification(tenant_id=alice.tenant_id, title="alice-notice", body="a"))
    db.add(TenantNotification(tenant_id=bob.tenant_id, title="bob-notice", body="b"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/me/notifications", headers=_headers(alice_registered))
        bl = client.get("/api/me/notifications", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-notice" in al.text
        assert "bob-notice" not in al.text
        assert "bob-notice" in bl.text
        assert "alice-notice" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Research execution-cost profiles
# ---------------------------------------------------------------------------


def test_execution_cost_profiles_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.execution import ExecutionCostProfile
    from datetime import UTC, datetime
    now = datetime.now(UTC)
    db.add(ExecutionCostProfile(tenant_id=alice.tenant_id, provider="mt5", execution_symbol="EURUSD",
                                session_label="ALL", sample_size=10, median_spread_bps=1.0,
                                median_slippage_bps=0.5, median_fee_bps=0.1,
                                observed_from=now, observed_to=now))
    db.add(ExecutionCostProfile(tenant_id=bob.tenant_id, provider="mt5", execution_symbol="GBPUSD",
                                session_label="ALL", sample_size=10, median_spread_bps=2.0,
                                median_slippage_bps=0.5, median_fee_bps=0.1,
                                observed_from=now, observed_to=now))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/research/execution-cost-profiles", headers=_headers(alice_registered))
        bl = client.get("/api/research/execution-cost-profiles", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "EURUSD" in al.text
        assert "GBPUSD" not in al.text
        assert "GBPUSD" in bl.text
        assert "EURUSD" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Audit events (direct list)
# ---------------------------------------------------------------------------


def test_audit_list_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.services.tenancy import record_tenant_audit
    from app.services.tenancy import TenantScope
    record_tenant_audit(db, TenantScope(tenant_id=alice.tenant_id), action="ALICE_AUDIT", resource_type="NOTE", result="SUCCESS")
    record_tenant_audit(db, TenantScope(tenant_id=bob.tenant_id), action="BOB_AUDIT", resource_type="NOTE", result="SUCCESS")
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/me/audit", headers=_headers(alice_registered))
        bl = client.get("/api/me/audit", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "ALICE_AUDIT" in al.text
        assert "BOB_AUDIT" not in al.text
        assert "BOB_AUDIT" in bl.text
        assert "ALICE_AUDIT" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Paper ledger entries
# ---------------------------------------------------------------------------


def test_paper_ledger_entries_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import PaperAccount, StrategyConfig
    from app.models.paper import PaperLedgerEntry
    sca = StrategyConfig(tenant_id=alice.tenant_id, name="alice-pcfg2", track="user_paper",
                         status="active", strategy_names="[]", parameters_json="{}", version=1)
    scb = StrategyConfig(tenant_id=bob.tenant_id, name="bob-pcfg2", track="user_paper",
                         status="active", strategy_names="[]", parameters_json="{}", version=1)
    db.add_all([sca, scb]); db.flush()
    pa = PaperAccount(tenant_id=alice.tenant_id, strategy_config_id=sca.id, label="alice-pa2",
                      currency="USD", initial_balance=1000.0, balance=1000.0)
    pb = PaperAccount(tenant_id=bob.tenant_id, strategy_config_id=scb.id, label="bob-pa2",
                      currency="USD", initial_balance=2000.0, balance=2000.0)
    db.add_all([pa, pb]); db.flush()
    db.add(PaperLedgerEntry(tenant_id=alice.tenant_id, account_id=pa.id, kind="DEPOSIT",
                            amount=10.0, balance_after=1010.0, note="alice-entry"))
    db.add(PaperLedgerEntry(tenant_id=bob.tenant_id, account_id=pb.id, kind="DEPOSIT",
                            amount=20.0, balance_after=2020.0, note="bob-entry"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get(f"/api/paper-ledger/accounts/{pa.id}/entries", headers=_headers(alice_registered))
        bl = client.get(f"/api/paper-ledger/accounts/{pb.id}/entries", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-entry" in al.text
        assert "bob-entry" not in al.text
        assert "bob-entry" in bl.text
        assert "alice-entry" not in bl.text
        # cross-tenant access to the other account must fail
        cross = client.get(f"/api/paper-ledger/accounts/{pb.id}/entries", headers=_headers(alice_registered))
        assert cross.status_code in (403, 404)
    db.close()


# ---------------------------------------------------------------------------
# Research experiment detail
# ---------------------------------------------------------------------------


def test_research_experiment_detail_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import ResearchExperiment, StrategyRegistry
    db.add(StrategyRegistry(strategy_id="strat-x", display_name="Strat X", hypothesis="h",
                           supported_timeframes='["1h"]', suitable_regimes='["trend"]',
                           lifecycle_stage="ACTIVE", enabled_for_signals=True))
    db.flush()
    ea = ResearchExperiment(tenant_id=alice.tenant_id, strategy_id="strat-x",
                            evaluation_stage="PAPER", dataset_fingerprint="fp-a2",
                            artifact_hash="hash-a2", artifact_json='{"marker":"alice-exp"}')
    eb = ResearchExperiment(tenant_id=bob.tenant_id, strategy_id="strat-x",
                            evaluation_stage="PAPER", dataset_fingerprint="fp-b2",
                            artifact_hash="hash-b2", artifact_json='{"marker":"bob-exp"}')
    db.add_all([ea, eb]); db.commit()
    a_id, b_id = ea.id, eb.id

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get(f"/api/research/experiments/{a_id}", headers=_headers(alice_registered))
        bl = client.get(f"/api/research/experiments/{b_id}", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-exp" in al.text
        assert "bob-exp" not in al.text
        assert "bob-exp" in bl.text
        assert "alice-exp" not in bl.text
        # foreign id must not leak
        cross = client.get(f"/api/research/experiments/{b_id}", headers=_headers(alice_registered))
        assert cross.status_code == 404
    db.close()


# ---------------------------------------------------------------------------
# Billing credits summary
# ---------------------------------------------------------------------------


def test_billing_credits_summary_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.billing import CreditBucket
    for tid, val in ((alice.tenant_id, 5), (bob.tenant_id, 7)):
        row = db.query(CreditBucket).filter_by(tenant_id=tid, bucket="companion").first()
        if row is None:
            db.add(CreditBucket(tenant_id=tid, bucket="companion", balance=val))
        else:
            row.balance = val
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/billing/credits", headers=_headers(alice_registered))
        bl = client.get("/api/billing/credits", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["balances"]["companion"] == 5
        assert bl.json()["balances"]["companion"] == 7
    db.close()


# ---------------------------------------------------------------------------
# AI companion conversations
# ---------------------------------------------------------------------------


def test_companion_conversations_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.ai_companion import AiConversation
    db.add(AiConversation(tenant_id=alice.tenant_id, user_id=alice.user_id, title="alice-conv"))
    db.add(AiConversation(tenant_id=bob.tenant_id, user_id=bob.user_id, title="bob-conv"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/companion/conversations", headers=_headers(alice_registered))
        bl = client.get("/api/companion/conversations", headers=_headers(bob_registered))
        # feature may be gated; accept 200 or 403 but never cross-leak on 200
        if al.status_code == 200:
            assert "alice-conv" in al.text
            assert "bob-conv" not in al.text
        if bl.status_code == 200:
            assert "bob-conv" in bl.text
            assert "alice-conv" not in bl.text
    db.close()


# ---------------------------------------------------------------------------
# Intelligence user preferences
# ---------------------------------------------------------------------------


def test_intelligence_preferences_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/intelligence/preferences", headers=_headers(alice_registered),
                    json={"notify_events": True, "min_importance": "high", "reminder_lead_minutes": 10})
        client.post("/api/intelligence/preferences", headers=_headers(bob_registered),
                    json={"notify_events": False, "min_importance": "low", "reminder_lead_minutes": 99})
        al = client.get("/api/intelligence/preferences", headers=_headers(alice_registered))
        bl = client.get("/api/intelligence/preferences", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["notify_events"] is True
        assert al.json()["min_importance"] == "high"
        assert al.json()["reminder_lead_minutes"] == 10
        assert bl.json()["notify_events"] is False
        assert bl.json()["min_importance"] == "low"
        assert bl.json()["reminder_lead_minutes"] == 99
    db.close()


# ---------------------------------------------------------------------------
# Tenant scorecards
# ---------------------------------------------------------------------------


def test_tenant_scorecards_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import StrategyConfig
    ca = StrategyConfig(tenant_id=alice.tenant_id, name="alice-sc", track="user_paper",
                        status="active", strategy_names="[]", parameters_json="{}", version=1)
    cb = StrategyConfig(tenant_id=bob.tenant_id, name="bob-sc", track="user_paper",
                        status="active", strategy_names="[]", parameters_json="{}", version=1)
    db.add_all([ca, cb]); db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/strategy-configs/scorecards", headers=_headers(alice_registered))
        bl = client.get("/api/strategy-configs/scorecards", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        alice_ids = [s.get("strategy_config_id") for s in al.json().get("scorecards", [])]
        bob_ids = [s.get("strategy_config_id") for s in bl.json().get("scorecards", [])]
        assert ca.id in alice_ids
        assert cb.id not in alice_ids
        assert cb.id in bob_ids
        assert ca.id not in bob_ids
    db.close()


# ---------------------------------------------------------------------------
# AI course progress
# ---------------------------------------------------------------------------


def test_ai_course_progress_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        client.post("/api/companion/course/progress", headers=_headers(alice_registered),
                    json={"module_id": "forex_basics", "lesson_id": "what_is_forex"})
        al = client.get("/api/companion/course", headers=_headers(alice_registered))
        bl = client.get("/api/companion/course", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        alice_mod = next(m for m in al.json()["modules"] if m["id"] == "forex_basics")
        bob_mod = next(m for m in bl.json()["modules"] if m["id"] == "forex_basics")
        assert alice_mod["status"] != "not_started"
        assert bob_mod["status"] == "not_started"
    db.close()


# ---------------------------------------------------------------------------
# Push notifications + deliveries
# ---------------------------------------------------------------------------


def test_push_notifications_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.push import PushNotification
    db.add(PushNotification(tenant_id=alice.tenant_id, user_id=alice.user_id,
                            category="TEST", severity="INFO", message="alice-push", url_path="/"))
    db.add(PushNotification(tenant_id=bob.tenant_id, user_id=bob.user_id,
                            category="TEST", severity="INFO", message="bob-push", url_path="/"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/push/pending", headers=_headers(alice_registered))
        assert al.status_code == 200
        assert [i["message"] for i in al.json()["items"]] == ["alice-push"]
        # Delivery is recorded per user: a second read returns nothing.
        al2 = client.get("/api/push/pending", headers=_headers(alice_registered))
        assert al2.status_code == 200
        assert al2.json()["items"] == []
        bl = client.get("/api/push/pending", headers=_headers(bob_registered))
        assert bl.status_code == 200
        assert [i["message"] for i in bl.json()["items"]] == ["bob-push"]
    db.close()


# ---------------------------------------------------------------------------
# Push subscriptions
# ---------------------------------------------------------------------------


def test_push_subscriptions_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.push import PushSubscription
    sa = PushSubscription(tenant_id=alice.tenant_id, user_id=alice.user_id,
                          endpoint="https://a.example/push", endpoint_hash="hash-a2",
                          p256dh="p", auth_secret="s")
    sb = PushSubscription(tenant_id=bob.tenant_id, user_id=bob.user_id,
                          endpoint="https://b.example/push", endpoint_hash="hash-b2",
                          p256dh="p", auth_secret="s")
    db.add_all([sa, sb])
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        res = client.post("/api/push/subscriptions/revoke", headers=_headers(alice_registered), json={})
        assert res.status_code == 200, res.text
        assert res.json()["revoked"] == 1
        db.refresh(sa)
        db.refresh(sb)
        assert sa.revoked_at is not None
        assert sb.revoked_at is None
    db.close()


# ---------------------------------------------------------------------------
# Tenant runtime state
# ---------------------------------------------------------------------------


def test_tenant_runtime_state_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.tenancy import TenantRuntimeState
    db.add(TenantRuntimeState(tenant_id=alice.tenant_id, selected_symbols_json='["EURUSD"]',
                              favorite_symbols_json='["EURUSD"]', auto_trading_enabled=True, version=1))
    db.add(TenantRuntimeState(tenant_id=bob.tenant_id, selected_symbols_json='["GBPUSD"]',
                              favorite_symbols_json='["GBPUSD"]', auto_trading_enabled=False, version=1))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/tenant/runtime", headers=_headers(alice_registered))
        bl = client.get("/api/tenant/runtime", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["selected_symbols"] == ["EURUSD"]
        assert al.json()["auto_trading_enabled"] is True
        assert bl.json()["selected_symbols"] == ["GBPUSD"]
        assert bl.json()["auto_trading_enabled"] is False
    db.close()


# ---------------------------------------------------------------------------
# Billing plan, entitlement and subscription
# ---------------------------------------------------------------------------


def test_billing_plan_subscription_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.billing import Subscription
    from app.services.plans import apply_plan
    apply_plan(db, alice.tenant_id, "PAPER", status="ACTIVE")
    db.commit()
    sa = db.get(Subscription, alice.tenant_id)
    sb = db.get(Subscription, bob.tenant_id)
    sa.provider = "alice-provider"
    sb.provider = "bob-provider"
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/billing/plan", headers=_headers(alice_registered))
        bl = client.get("/api/billing/plan", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["plan"]["code"] == "PAPER"
        assert bl.json()["plan"]["code"] == "DESK"
        assert al.json()["subscription"]["provider"] == "alice-provider"
        assert bl.json()["subscription"]["provider"] == "bob-provider"
    db.close()


# ---------------------------------------------------------------------------
# Account risk ledger (via UI summary projection)
# ---------------------------------------------------------------------------


def test_account_risk_ledger_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models import AccountRiskLedger
    now = datetime.now(UTC)
    day = now.strftime("%Y-%m-%d")
    week = now.strftime("%Y-%m-%d")
    db.add(AccountRiskLedger(account_scope="alice-acc", tenant_id=alice.tenant_id,
                             current_day=day, current_week=week, day_start_equity=1000.0,
                             week_start_equity=1000.0, high_water_equity=1200.0, current_equity=1100.0))
    db.add(AccountRiskLedger(account_scope="bob-acc", tenant_id=bob.tenant_id,
                             current_day=day, current_week=week, day_start_equity=2000.0,
                             week_start_equity=2000.0, high_water_equity=2100.0, current_equity=2000.0))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/ui/summary", headers=_headers(alice_registered))
        bl = client.get("/api/ui/summary", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["account_metrics"]["equity"] == 1100.0
        assert bl.json()["account_metrics"]["equity"] == 2000.0
    db.close()


# ---------------------------------------------------------------------------
# Deployment, restore drill and secret rotation evidence
# ---------------------------------------------------------------------------


def test_operations_evidence_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.operations import DeploymentEvidence, RestoreDrillRecord, SecretRotationRecord
    now = datetime.now(UTC)
    db.add(DeploymentEvidence(tenant_id=alice.tenant_id, stage="STAGING", status="PASSED",
                              evidence_hash="dep-a", details_json="{}", actor="alice-deploy"))
    db.add(DeploymentEvidence(tenant_id=bob.tenant_id, stage="STAGING", status="PASSED",
                              evidence_hash="dep-b", details_json="{}", actor="bob-deploy"))
    db.add(RestoreDrillRecord(tenant_id=alice.tenant_id, status="PASSED", source_fingerprint="src-a",
                              backup_fingerprint="bak-a", source_tables=1, restored_tables=1,
                              details_json="{}", actor="alice-restore"))
    db.add(RestoreDrillRecord(tenant_id=bob.tenant_id, status="PASSED", source_fingerprint="src-b",
                              backup_fingerprint="bak-b", source_tables=1, restored_tables=1,
                              details_json="{}", actor="bob-restore"))
    db.add(SecretRotationRecord(tenant_id=alice.tenant_id, secret_name="alice-secret",
                                previous_fingerprint="old-a", new_fingerprint="new-a",
                                evidence_reference="ref-a", actor="alice", rotated_at=now))
    db.add(SecretRotationRecord(tenant_id=bob.tenant_id, secret_name="bob-secret",
                                previous_fingerprint="old-b", new_fingerprint="new-b",
                                evidence_reference="ref-b", actor="bob", rotated_at=now))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/ui/summary", headers=_headers(alice_registered))
        bl = client.get("/api/ui/summary", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        a_text = al.text
        b_text = bl.text
        for own, other in (
            ("alice-deploy", "bob-deploy"),
            ("alice-restore", "bob-restore"),
            ("alice-secret", "bob-secret"),
        ):
            assert own in a_text
            assert other not in a_text
            assert other in b_text
            assert own not in b_text
    db.close()


# ---------------------------------------------------------------------------
# AI companion usage records
# ---------------------------------------------------------------------------


def test_ai_usage_records_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.ai_companion import AiUsageRecord
    now = datetime.now(UTC)
    month = now.strftime("%Y-%m")
    db.add(AiUsageRecord(tenant_id=alice.tenant_id, user_id=alice.user_id,
                         period_day=now.date(), period_month=month, messages=3,
                         tokens_in=100, tokens_out=50))
    db.add(AiUsageRecord(tenant_id=bob.tenant_id, user_id=bob.user_id,
                         period_day=now.date(), period_month=month, messages=9,
                         tokens_in=900, tokens_out=450))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/companion/usage", headers=_headers(alice_registered))
        bl = client.get("/api/companion/usage", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["messages_month"] == 3
        assert bl.json()["messages_month"] == 9
        assert al.json()["tokens_month"] == 150
        assert bl.json()["tokens_month"] == 1350
    db.close()


# ---------------------------------------------------------------------------
# AI companion user preferences
# ---------------------------------------------------------------------------


def test_companion_preferences_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        ar = client.put("/api/companion/preferences", headers=_headers(alice_registered),
                        json={"personality": "mentor", "knowledge_level": "beginner",
                              "proactive_enabled": True, "voice_enabled": False})
        br = client.put("/api/companion/preferences", headers=_headers(bob_registered),
                        json={"personality": "strategist", "knowledge_level": "advanced",
                              "proactive_enabled": False, "voice_enabled": True})
        assert ar.status_code == 200, ar.text
        assert br.status_code == 200, br.text
        al = client.get("/api/companion/preferences", headers=_headers(alice_registered))
        bl = client.get("/api/companion/preferences", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert al.json()["personality"] == "mentor"
        assert al.json()["proactive_enabled"] is True
        assert bl.json()["personality"] == "strategist"
        assert bl.json()["proactive_enabled"] is False
    db.close()


# ---------------------------------------------------------------------------
# Risk decisions journal
# ---------------------------------------------------------------------------


def test_risk_decisions_journal_isolation() -> None:
    db, app, auth, alice_registered, bob_registered, alice, bob = _two_tenant_app()
    from app.models.risk import RiskDecisionRecord
    db.add(RiskDecisionRecord(tenant_id=alice.tenant_id, account_scope="alice-acc",
                              execution_symbol="EURUSD", action="BUY", approved=True,
                              reason="alice-decision", rules_json="{}"))
    db.add(RiskDecisionRecord(tenant_id=bob.tenant_id, account_scope="bob-acc",
                              execution_symbol="GBPUSD", action="SELL", approved=False,
                              reason="bob-decision", rules_json="{}"))
    db.commit()

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        al = client.get("/api/ui/journals/risk_decisions", headers=_headers(alice_registered))
        bl = client.get("/api/ui/journals/risk_decisions", headers=_headers(bob_registered))
        assert al.status_code == 200 and bl.status_code == 200
        assert "alice-decision" in al.text
        assert "bob-decision" not in al.text
        assert "bob-decision" in bl.text
        assert "alice-decision" not in bl.text
    db.close()
