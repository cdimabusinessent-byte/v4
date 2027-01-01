"""Cross-pair Signals endpoint: one entry per pair, server-owned snapshots."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.main import create_app, get_db, get_trading_service
from app.models import AppUser
from tests.test_signal_dashboard import (
    EMAIL,
    FakeTradingService,
    _database,
    _signed_in_client,
)


@pytest.fixture(autouse=True)
def _isolate_mt5_symbols(monkeypatch):
    """Keep local .env MT5 symbol settings out of these tests."""
    monkeypatch.setenv("MT5_SYMBOL", "")
    monkeypatch.setenv("MT5_SYMBOLS", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_signals_opportunities_returns_one_entry_per_pair() -> None:
    db, _ = _database()
    client, _token = _signed_in_client(db)
    try:
        for path in ("/api/signals/opportunities", "/api/signal-dashboard/opportunities"):
            answer = client.get(path)
            assert answer.status_code == 200, answer.text[:300]
            body = answer.json()
            assert body["timeframe"] == "1h"
            symbols = [item["symbol"] for item in body["items"]]
            assert symbols[:2] == ["EURUSDz", "XAUUSDz"]
            assert len(symbols) == 3
            assert len(set(symbols)) == 3
            for item in body["items"]:
                assert item["timeframe"] == "1h"
                assert item["error"] is None
            execution_item = body["items"][0]
            assert execution_item["snapshot"]["suggested_action"] == "BUY"
            for item in body["items"][1:]:
                assert item["snapshot"] is None
                assert item.get("upgrade_required") is True

        chosen = client.get("/api/signals/opportunities", params={"timeframe": "4h"})
        assert chosen.status_code == 200, chosen.text[:300]
        assert chosen.json()["timeframe"] == "4h"
        assert chosen.json()["items"][0]["snapshot"]["market_data_provider"] == "binance-4h"

        bad = client.get("/api/signals/opportunities", params={"timeframe": "9h"})
        assert bad.status_code == 400
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_signals_opportunities_requires_sign_in() -> None:
    db, _ = _database()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_trading_service] = lambda: FakeTradingService()
    client = TestClient(app)
    client.__enter__()
    try:
        answer = client.get("/api/signals/opportunities")
        assert answer.status_code in (401, 403)
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_signal_dashboard_renders_cross_pair_section() -> None:
    db, _ = _database()
    client, _token = _signed_in_client(db)
    try:
        page = client.get("/ui/signal-dashboard")
        assert page.status_code == 200, page.text[:300]
        assert 'data-cross-pair-signals' in page.text
        assert 'data-cross-pair-list' in page.text
        assert 'data-cross-pair-refresh' in page.text

        script = client.get("/static/js/signal_dashboard.js").text
        assert "loadCrossPair" in script
        assert "/api/signals/opportunities" in script
    finally:
        client.__exit__(None, None, None)
        db.close()
