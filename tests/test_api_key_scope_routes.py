"""Route-level tests for per-key write scopes.

Every route wired to ``require_scoped_write`` is called with:
- an unscoped API key (refused with the scope message), and
- a key that has the matching scope (auth passes and the write runs).

Other routes stay session-only: a key with every scope still gets the
read-only refusal on them.
"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.strategy.engine import strategy_catalog_names
from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.api_keys import API_KEY_SCOPES
from app.services.auth import MobileAuthService
from app.services.operations import OperationsService
from app.services.plans import apply_plan
from app.services.risk_controls import EmergencyStopService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenant_scorecards import TenantScorecardService

PASSWORD = "correct-horse-battery-staple"
READ_ONLY_DETAIL = "API keys have read-only access. Sign in to change this."


def scope_detail(scope: str) -> str:
    return f"API key does not have the '{scope}' scope."


class FakeTradingService:
    def __init__(self) -> None:
        self.backtests: list[dict] = []

    async def run_backtest(self, **kwargs):
        self.backtests.append(kwargs)
        return {"ok": True}

    async def run_portfolio_backtest(self, symbols, **kwargs):
        return {"symbols": symbols, "ok": True}

    async def run_professional_analysis_execution(self, db, **kwargs):
        return {"ok": True, **kwargs}

    async def manage_open_positions(self, db, scope):
        return []


class FakeProfileService:
    def update_signal_settings(self, db, profile_id, scope, **kwargs):
        return {"profile_id": profile_id, "updated": True, **kwargs}

    def rollback_signal_settings(self, db, profile_id, scope):
        return {"profile_id": profile_id, "rolled_back": True}


def _make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def _settings(tmp_path) -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        saas_cookie_secure=False,
        mt5_profile_encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"],
        trading_settings_path=str(tmp_path / "trading_settings.json"),
    )


def _setup(tmp_path) -> tuple[TestClient, Session, dict[str, str], Settings]:
    db = _make_db()
    auth = MobileAuthService()
    registered = auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="scoperoutes@example.com",
            password=PASSWORD,
            display_name="Scopes",
            device_name="test",
        ),
    )
    tenant_id = registered["user"]["tenant_id"]
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    login = MobileAuthService().login_user(
        db,
        MobileAuthLoginRequest(email="scoperoutes@example.com", password=PASSWORD),
    )
    session_headers = {"Authorization": f"Bearer {login['session']['token']}"}

    settings = _settings(tmp_path)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    # Set state after startup: the lifespan replaces the services.
    app.state.settings = settings
    app.state.mobile_auth_service = auth
    app.state.operations = OperationsService()
    app.state.emergency_stop = EmergencyStopService()
    app.state.trading_service = FakeTradingService()
    app.state.mt5_profile_service = FakeProfileService()
    app.state.strategy_config_service = StrategyConfigService(settings)
    app.state.tenant_scorecard_service = TenantScorecardService(settings)
    return client, db, session_headers, settings


def _key_headers(client: TestClient, session_headers: dict[str, str], scopes: list[str]) -> dict[str, str]:
    created = client.post(
        "/api/me/api-keys",
        headers=session_headers,
        json={"label": "Scope " + (",".join(scopes) or "none"), "scopes": scopes},
    )
    assert created.status_code == 200, created.text
    return {"Authorization": f"Bearer {created.json()['key']}"}


def _all_routes(tmp_path):
    """Yield (method, path, payload, scope) for every wired write route."""
    return [
        ("post", "/api/operations/events", {"category": "SECURITY", "message": "scope test"}, "operations.write"),
        ("post", "/api/positions/manage", {"broker_tickets": [" "], "reason": "scope test"}, "trading.write"),
        ("post", "/api/analysis/pro/execute", {"symbol": "EURUSDz"}, "trading.write"),
        ("post", "/api/risk/emergency-stop", {"enabled": True, "reason": "scope test"}, "risk.write"),
        ("post", "/api/backtest/run?history_limit=100", None, "research.write"),
        ("post", "/api/backtest/run-mt5-batch?symbols=EURUSDz", None, "research.write"),
        ("post", "/api/backtest/portfolio?history_limit=200", {"symbols": ["EURUSD", "GBPUSD"]}, "research.write"),
        (
            "post",
            "/api/research/execution-cost-observations",
            {
                "provider": "MT5",
                "execution_symbol": "EURUSDz",
                "spread_bps": 1.0,
                "slippage_bps": 0.5,
                "fee_bps": 0.0,
            },
            "research.write",
        ),
        (
            "post",
            "/api/strategy-configs",
            {"name": "Scope config", "strategy_names": [strategy_catalog_names()[0]]},
            "strategies.write",
        ),
        ("patch", "/api/strategy-configs/1", {"name": "Renamed"}, "strategies.write"),
        ("post", "/api/strategy-configs/1/activate", None, "strategies.write"),
        ("post", "/api/strategy-configs/1/deactivate", None, "strategies.write"),
        ("post", "/api/strategy-configs/1/scorecard/refresh", None, "strategies.write"),
        ("delete", "/api/strategy-configs/1", None, "strategies.write"),
        (
            "post",
            "/api/trading-settings",
            {
                "break_even_r": 1.2,
                "partial_target_r": 2.4,
                "partial_fraction": 0.4,
                "trailing_distance_r": 0.8,
                "maximum_holding_minutes": 600,
                "trailing_mode": "r",
                "trend_break_exit_enabled": False,
            },
            "settings.write",
        ),
        (
            "post",
            "/api/mt5/profiles/1/signal-settings",
            {"signal_engine_key": "rsi", "strategy_execution_mode": "single", "confirmed": True},
            "settings.write",
        ),
        ("post", "/api/mt5/profiles/1/signal-settings/rollback", None, "settings.write"),
    ]


def _call(client: TestClient, method: str, path: str, headers: dict[str, str], payload=None):
    kwargs = {"headers": headers}
    if payload is not None:
        kwargs["json"] = payload
    return getattr(client, method)(path, **kwargs)


def test_every_wired_route_refuses_unscoped_key_and_accepts_scoped_key(tmp_path) -> None:
    client, db, session_headers, _ = _setup(tmp_path)
    try:
        unscoped = _key_headers(client, session_headers, [])
        scoped = _key_headers(client, session_headers, sorted(API_KEY_SCOPES))

        # Unscoped keys get the scope refusal on every route.
        for method, path, payload, scope in _all_routes(tmp_path):
            response = _call(client, method, path, unscoped, payload)
            assert response.status_code == 403, f"{method} {path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == scope_detail(scope), f"{method} {path}"

        # A key with every scope passes. Some paths use id 1, so create a
        # real event and strategy config first where the route needs one.
        event = client.post(
            "/api/operations/events",
            headers=scoped,
            json={"category": "SECURITY", "message": "scope test"},
        )
        assert event.status_code == 200, event.text
        event_id = event.json()["id"]
        resolved = client.post(f"/api/operations/events/{event_id}/resolve", headers=scoped)
        assert resolved.status_code == 200, resolved.text

        created = client.post(
            "/api/strategy-configs",
            headers=scoped,
            json={"name": "Scope config", "strategy_names": [strategy_catalog_names()[0]]},
        )
        assert created.status_code == 200, created.text
        config_id = created.json()["config"]["id"]

        for method, path, payload, scope in _all_routes(tmp_path):
            if "strategy-configs/1" in path:
                path = path.replace("strategy-configs/1", f"strategy-configs/{config_id}")
            if path == "/api/strategy-configs" and method == "post":
                # Create was just called above; use a second name to prove it again.
                payload = {"name": "Scope config 2", "strategy_names": [strategy_catalog_names()[0]]}
            response = _call(client, method, path, scoped, payload)
            assert response.status_code == 200, f"{method} {path}: {response.status_code} {response.text}"
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_unscoped_key_gets_scope_specific_message_on_each_scope_group(tmp_path) -> None:
    client, db, session_headers, _ = _setup(tmp_path)
    try:
        unscoped = _key_headers(client, session_headers, [])
        probes = [
            ("post", "/api/operations/events", {"category": "SECURITY", "message": "probe"}, "operations.write"),
            ("post", "/api/positions/manage", {"broker_tickets": [" "], "reason": "probe"}, "trading.write"),
            ("post", "/api/analysis/pro/execute", {"symbol": "EURUSDz"}, "trading.write"),
            ("post", "/api/risk/emergency-stop", {"enabled": True, "reason": "probe"}, "risk.write"),
            ("post", "/api/backtest/run", None, "research.write"),
            ("post", "/api/backtest/portfolio", {"symbols": ["EURUSD", "GBPUSD"], "history_limit": 200}, "research.write"),
            (
                "post",
                "/api/research/execution-cost-observations",
                {"provider": "MT5", "execution_symbol": "EURUSDz", "spread_bps": 1, "slippage_bps": 0, "fee_bps": 0},
                "research.write",
            ),
            (
                "post",
                "/api/strategy-configs",
                {"name": "Probe", "strategy_names": [strategy_catalog_names()[0]]},
                "strategies.write",
            ),
            (
                "post",
                "/api/trading-settings",
                {
                    "break_even_r": 1.0,
                    "partial_target_r": 2.0,
                    "partial_fraction": 0.5,
                    "trailing_distance_r": 1.0,
                    "maximum_holding_minutes": 1440,
                    "trailing_mode": "r",
                },
                "settings.write",
            ),
            (
                "post",
                "/api/mt5/profiles/1/signal-settings",
                {"signal_engine_key": "rsi", "strategy_execution_mode": "single", "confirmed": True},
                "settings.write",
            ),
        ]
        for method, path, payload, scope in probes:
            response = _call(client, method, path, unscoped, payload)
            assert response.status_code == 403, f"{method} {path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == scope_detail(scope), f"{method} {path}"

        # A key with one scope is still refused by another scope group.
        operations_only = _key_headers(client, session_headers, ["operations.write"])
        refused = client.post(
            "/api/risk/emergency-stop",
            headers=operations_only,
            json={"enabled": True, "reason": "probe"},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == scope_detail("risk.write")
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_session_only_routes_stay_read_only_for_a_fully_scoped_key(tmp_path) -> None:
    client, db, session_headers, _ = _setup(tmp_path)
    try:
        scoped = _key_headers(client, session_headers, sorted(API_KEY_SCOPES))
        probes = [
            ("post", "/api/me/api-keys", {"label": "Nope"}),
            ("post", "/api/tenant/members/invites", {"email": "new@example.com", "role": "VIEWER"}),
            ("post", "/api/me/notifications/read", {"notification_id": 1}),
            ("post", "/api/signal-dashboard/remind", {"symbol": "EURUSDz"}),
        ]
        for method, path, payload in probes:
            response = _call(client, method, path, scoped, payload)
            assert response.status_code == 403, f"{method} {path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == READ_ONLY_DETAIL, f"{method} {path}"
    finally:
        client.__exit__(None, None, None)
        db.close()
