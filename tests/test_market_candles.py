"""Focused tests for the /api/market/candles endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db, get_trading_service
from app.models import Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery-staple"


class FakeTradingService:
    def __init__(self, candles=None, error=None):
        self._candles = candles if candles is not None else []
        self._error = error

    async def get_market_candles(self, symbol, interval, limit, **kwargs):
        if self._error is not None:
            raise self._error
        return self._candles


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _signed_in_client(db: Session, fake_service):
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_trading_service] = lambda: fake_service
    client = TestClient(app)
    client.__enter__()
    app.state.mobile_auth_service = auth
    signed_in = client.post(
        "/api/auth/login",
        json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
    )
    assert signed_in.status_code == 200, signed_in.text
    return client


def test_candles_success() -> None:
    db, _ = _database()
    canned = [
        {"time": 1, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 10.0},
        {"time": 2, "open": 1.05, "high": 1.15, "low": 1.0, "close": 1.1, "volume": 12.0},
    ]
    client = _signed_in_client(db, FakeTradingService(candles=canned))
    try:
        response = client.get("/api/market/candles", params={"symbol": "EURUSDz", "limit": 2})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["symbol"] == "EURUSDz"
        assert body["candles"] == canned
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_candles_empty() -> None:
    db, _ = _database()
    client = _signed_in_client(db, FakeTradingService(candles=[]))
    try:
        response = client.get("/api/market/candles", params={"symbol": "EURUSDz"})
        assert response.status_code == 200, response.text
        assert response.json()["candles"] == []
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_candles_batch() -> None:
    db, _ = _database()
    canned = {"EURUSDz": [{"time": 1, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 10.0}]}
    calls: list[dict] = []

    class FakeBatchService:
        async def get_market_candles(self, symbol, interval, limit, **kwargs):
            calls.append({"symbol": symbol, "provider_aware": kwargs.get("provider_aware", False)})
            return canned.get(symbol, [])

    client = _signed_in_client(db, FakeBatchService())
    try:
        response = client.get("/api/market/candles-batch", params={"symbols": "EURUSDz,NOPE"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert "EURUSDz" in body["results"]
        assert body["results"]["EURUSDz"] == canned["EURUSDz"]
        assert body["results"]["NOPE"] == []
        assert all(call["provider_aware"] is False for call in calls)

        calls.clear()
        aware = client.get(
            "/api/market/candles-batch",
            params={"symbols": "EURUSDz", "interval": "1h", "limit": "16", "provider_aware": "1"},
        )
        assert aware.status_code == 200, aware.text
        assert calls == [{"symbol": "EURUSDz", "provider_aware": True}]
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_candles_error_returns_502() -> None:
    db, _ = _database()
    client = _signed_in_client(db, FakeTradingService(error=RuntimeError("boom")))
    try:
        response = client.get("/api/market/candles", params={"symbol": "EURUSDz"})
        assert response.status_code == 502, response.text
        assert "boom" in response.json()["detail"]
    finally:
        client.__exit__(None, None, None)
        db.close()
