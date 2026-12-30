"""Focused tests for the /api/market/candles endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import pytest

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
        assert body["indicators"]["rsi"] is None
    finally:
        client.__exit__(None, None, None)
        db.close()


def _cache_rows(now, count: int = 5) -> list[list[float]]:
    rows: list[list[float]] = []
    base = int(now.timestamp())
    for index in range(count):
        price = 1.1 + 0.001 * index
        rows.append([base + 3600 * index, price, price + 0.002, price - 0.002, price + 0.001, 100 + index])
    return rows


def test_candles_use_the_shared_cache_before_the_provider() -> None:
    from datetime import UTC, datetime

    from app.services.intelligence.candle_cache import store_candles

    db, _ = _database()
    now = datetime.now(UTC)
    store_candles(db, "EURUSD", "1h", _cache_rows(now), provider="mt5", now=now)

    calls: list[str] = []

    class CountingService:
        async def get_market_candles(self, symbol, interval, limit, **kwargs):
            calls.append(symbol)
            return []

    client = _signed_in_client(db, CountingService())
    try:
        # The chart asks for the broker name; the cache holds the plain pair.
        response = client.get(
            "/api/market/candles", params={"symbol": "EURUSDz", "interval": "1h", "limit": 5}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert calls == []
        assert len(body["candles"]) == 5
        assert body["candles"][0]["close"] == pytest.approx(1.101, abs=1e-9)
        assert set(body["candles"][0]) == {"time", "open", "high", "low", "close", "volume"}
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_a_stale_shared_cache_falls_through_to_the_provider() -> None:
    from datetime import UTC, datetime, timedelta

    from app.services.intelligence.candle_cache import store_candles

    db, _ = _database()
    now = datetime.now(UTC)
    store_candles(db, "EURUSD", "1h", _cache_rows(now), provider="mt5", now=now - timedelta(hours=1))
    canned = [{"time": 9, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 10.0}]
    calls: list[str] = []

    class CountingService:
        async def get_market_candles(self, symbol, interval, limit, **kwargs):
            calls.append(symbol)
            return canned

    client = _signed_in_client(db, CountingService())
    try:
        response = client.get("/api/market/candles", params={"symbol": "EURUSD", "interval": "1h", "limit": 5})
        assert response.status_code == 200, response.text
        assert calls == ["EURUSD"]
        assert response.json()["candles"] == canned
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_candles_include_server_rsi_indicator() -> None:
    db, _ = _database()
    rising = [
        {"time": index, "open": 1.0 + index * 0.001, "high": 1.01 + index * 0.001,
         "low": 0.99 + index * 0.001, "close": 1.0 + index * 0.001, "volume": 10.0}
        for index in range(30)
    ]
    client = _signed_in_client(db, FakeTradingService(candles=rising))
    try:
        response = client.get("/api/market/candles", params={"symbol": "EURUSDz", "limit": 30})
        assert response.status_code == 200, response.text
        assert response.json()["indicators"]["rsi"] == 100.0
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
