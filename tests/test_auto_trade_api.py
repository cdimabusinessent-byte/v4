from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db, get_trading_service
from app.models import Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService


EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery-staple"


def _database():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


class _FakeTradingService:
    def __init__(self, states):
        self._states = states

    def get_available_execution_symbols(self):
        return []

    def get_selected_execution_symbols(self):
        return []

    def get_strategy_catalog(self):
        return []

    def get_symbol_execution_volumes(self):
        return {}

    def get_auto_trade_toggle_states(self):
        return self._states


def _signed_in_client(db, states):
    auth = MobileAuthService()
    auth.register_user(db, MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"))
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_trading_service] = lambda: _FakeTradingService(states)
    client = TestClient(app)
    client.__enter__()
    app.state.mobile_auth_service = auth
    # Auto-trade toggles are a platform-admin (global) setting.
    from app.models import TenantMembership
    membership = db.query(TenantMembership).first()
    if membership is not None:
        membership.role = "PLATFORM_ADMIN"
        db.commit()
    app.state.settings.saas_platform_admin_enabled = True
    signed_in = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"})
    assert signed_in.status_code == 200, signed_in.text
    return client, signed_in.json()["csrf_token"], app


def test_auto_trade_symbols_returns_persisted_states() -> None:
    db, _ = _database()
    states = [{"symbol": "EURUSDz", "enabled": False}, {"symbol": "GBPUSDz", "enabled": True}]
    client, token, app = _signed_in_client(db, states)
    try:
        answer = client.get("/api/settings/auto-trade-symbols", headers={"X-CSRF-Token": token})
        assert answer.status_code == 200, answer.text
        assert answer.json()["items"] == states
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_auto_trade_symbols_returns_empty_when_none() -> None:
    db, _ = _database()
    client, token, app = _signed_in_client(db, [])
    try:
        answer = client.get("/api/settings/auto-trade-symbols", headers={"X-CSRF-Token": token})
        assert answer.status_code == 200, answer.text
        assert answer.json()["items"] == []
    finally:
        client.__exit__(None, None, None)
        db.close()
