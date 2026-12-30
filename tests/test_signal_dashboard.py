"""Signal dashboard: pair signal page, signal API, and the "Remind me" push."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.domain.trading.snapshots import MarketSnapshot
from app.main import create_app, get_db, get_trading_service
from app.models import AppUser, Base, Mt5Profile
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.binance import SymbolRules

EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery-staple"


class FakeTradingService:
    def get_available_execution_symbols(self) -> list[str]:
        return ["EURUSDz", "XAUUSDz"]

    def get_selected_execution_symbols(self) -> list[str]:
        return ["EURUSDz"]

    def get_strategy_catalog(self) -> list[dict]:
        return []

    def get_symbol_execution_volumes(self) -> dict[str, float]:
        return {"EURUSDz": 0.01}

    async def build_snapshot_with_runtime_settings(
        self, _db: Session, runtime_settings, symbol: str
    ) -> MarketSnapshot:
        snapshot = await self.build_snapshot_for_symbol(_db, symbol)
        interval = runtime_settings.effective_strategy_candle_interval
        return replace(snapshot, market_data_provider=f"binance-{interval}")

    async def build_snapshot_for_symbol(self, _db: Session, symbol: str) -> MarketSnapshot:
        return MarketSnapshot(
            signal_symbol=symbol,
            market_data_symbol=symbol,
            execution_symbol=symbol,
            market_data_provider="binance",
            latest_price=1.085,
            rsi=55.0,
            position_quantity=0.0,
            suggested_action="BUY",
            strategy_vote_action="BUY",
            rules=SymbolRules(
                symbol=symbol,
                base_asset="EUR",
                quote_asset="USD",
                step_size=Decimal("0.01"),
                min_qty=Decimal("0.01"),
                min_notional=Decimal("10"),
            ),
            confidence=0.71,
            stop_loss=1.08,
            take_profit=1.095,
            regime="trend",
            strategy_names=["trend-following"],
            strategy_details=[
                {
                    "name": "trend-following",
                    "action": "BUY",
                    "confidence": 0.71,
                    "entry_price": 1.085,
                    "stop_loss": 1.08,
                    "take_profit": 1.095,
                    "entry_rule": "Pullback in an up trend.",
                    "exit_rule": "Target 2R.",
                }
            ],
        )


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _signed_in_client(db: Session):
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    db.add(
        Mt5Profile(
            tenant_id=user.tenant_id,
            owner_id=user.owner_id,
            label="Test account",
            login=123456,
            password_encrypted="test-ciphertext",
            server="Broker-Test",
            symbols_csv="EURUSDz,XAUUSDz",
            volume_lots=0.01,
            is_active=True,
        )
    )
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_trading_service] = lambda: FakeTradingService()
    client = TestClient(app)
    client.__enter__()
    app.state.mobile_auth_service = auth
    signed_in = client.post(
        "/api/auth/login",
        json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
    )
    assert signed_in.status_code == 200, signed_in.text
    return client, signed_in.json()["csrf_token"]


def test_signal_dashboard_page_and_pair_switch() -> None:
    db, _ = _database()
    client, _token = _signed_in_client(db)
    try:
        page = client.get("/ui/signal-dashboard")
        assert page.status_code == 200, page.text[:400]
        assert "Signal dashboard" in page.text
        assert "EURUSDz signal" in page.text
        assert "Remind me" in page.text
        assert "/ui/signal-dashboard" in client.get("/ui/command-center").text

        other = client.get("/ui/signal-dashboard", params={"symbol": "BTCUSDT"})
        assert other.status_code == 200, other.text[:400]
        assert "BTCUSDT" in other.text
        assert "Upgrade" in other.text
        assert "BUY" not in other.text

        # The user can choose the signal timeframe. The choice reaches the snapshot builder.
        assert 'name="timeframe"' in page.text
        four_hour = client.get(
            "/ui/signal-dashboard", params={"symbol": "EURUSDz", "timeframe": "4h"}
        )
        assert four_hour.status_code == 200, four_hour.text[:400]
        assert "BINANCE-4H" in four_hour.text
        assert 'value="4h" selected' in four_hour.text
        bad_page = client.get(
            "/ui/signal-dashboard", params={"symbol": "EURUSDz", "timeframe": "9h"}
        )
        assert bad_page.status_code == 200, bad_page.text[:400]
        assert 'value="1h" selected' in bad_page.text
        assert 'value="4h" selected' not in bad_page.text

        # All engine timeframes are offered. 5m and 1d reach the snapshot builder.
        for timeframe in ("1m", "5m", "15m", "1h", "4h", "1d"):
            assert f'value="{timeframe}"' in page.text
        five_minute = client.get(
            "/ui/signal-dashboard", params={"symbol": "EURUSDz", "timeframe": "5m"}
        )
        assert five_minute.status_code == 200, five_minute.text[:400]
        assert "BINANCE-5M" in five_minute.text
        assert 'value="5m" selected' in five_minute.text
        one_day = client.get(
            "/api/signal-dashboard/signal", params={"symbol": "EURUSDz", "timeframe": "1d"}
        )
        assert one_day.status_code == 200, one_day.text[:300]
        assert one_day.json()["timeframe"] == "1d"
        assert one_day.json()["snapshot"]["market_data_provider"] == "binance-1d"
        one_minute = client.get(
            "/api/signal-dashboard/signal", params={"symbol": "EURUSDz", "timeframe": "1m"}
        )
        assert one_minute.status_code == 200, one_minute.text[:300]
        assert one_minute.json()["snapshot"]["market_data_provider"] == "binance-1m"

        signal = client.get("/api/signal-dashboard/signal", params={"symbol": "EURUSDz"})
        assert signal.status_code == 200, signal.text[:300]
        assert signal.json()["snapshot"]["suggested_action"] == "BUY"
        assert signal.json()["timeframe"] == "1h"
        signal_4h = client.get(
            "/api/signal-dashboard/signal", params={"symbol": "EURUSDz", "timeframe": "4h"}
        )
        assert signal_4h.status_code == 200, signal_4h.text[:300]
        assert signal_4h.json()["timeframe"] == "4h"
        assert signal_4h.json()["snapshot"]["market_data_provider"] == "binance-4h"
        bad_signal = client.get(
            "/api/signal-dashboard/signal", params={"symbol": "EURUSDz", "timeframe": "9h"}
        )
        assert bad_signal.status_code == 400
        assert client.get("/api/signal-dashboard/signal", params={"symbol": "NOPE"}).status_code == 404
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_remind_me_queues_a_push_for_the_user() -> None:
    db, _ = _database()
    client, token = _signed_in_client(db)
    try:
        headers = {"X-CSRF-Token": token}
        # A write without the CSRF token is refused.
        assert client.post("/api/signal-dashboard/remind", json={"symbol": "EURUSDz"}).status_code == 403

        answer = client.post("/api/signal-dashboard/remind", json={"symbol": "EURUSDz"}, headers=headers)
        assert answer.status_code == 200, answer.text[:300]
        body = answer.json()
        assert body["queued"]
        assert body["symbol"] == "EURUSDz"
        assert "BUY" in body["message"]

        items = client.get("/api/push/pending").json()["items"]
        assert len(items) == 1
        assert items[0]["category"] == "SIGNAL_REMINDER"
        assert "EURUSDz signal: BUY" in items[0]["message"]
        assert items[0]["url"].startswith("/ui/signal-dashboard?symbol=EURUSDz")

        four_hour = client.post(
            "/api/signal-dashboard/remind",
            json={"symbol": "EURUSDz", "timeframe": "4h"},
            headers=headers,
        )
        assert four_hour.status_code == 200, four_hour.text[:300]
        assert four_hour.json()["timeframe"] == "4h"
        items = client.get("/api/push/pending").json()["items"]
        assert any(item["url"].endswith("&timeframe=4h") for item in items)

        bad_timeframe = client.post(
            "/api/signal-dashboard/remind",
            json={"symbol": "EURUSDz", "timeframe": "9h"},
            headers=headers,
        )
        assert bad_timeframe.status_code == 400

        unknown = client.post("/api/signal-dashboard/remind", json={"symbol": "NOPE"}, headers=headers)
        assert unknown.status_code == 404
        user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
        assert user is not None
    finally:
        client.__exit__(None, None, None)
        db.close()
