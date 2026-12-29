"""Trade-management settings page (plan point 5): save, validate, reload."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.main import create_app, get_db, get_trading_service
from app.models import Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.binance import SymbolRules
from app.services.trading_settings import (
    TradingSettingsError,
    apply_saved,
    current_payload,
    save_payload,
)

EMAIL = "owner@example.com"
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


class FakeTradingService:
    def get_available_execution_symbols(self) -> list[str]:
        return ["EURUSDz"]

    def get_selected_execution_symbols(self) -> list[str]:
        return ["EURUSDz"]

    def get_strategy_catalog(self) -> list[dict]:
        return []

    def get_symbol_execution_volumes(self) -> dict[str, float]:
        return {"EURUSDz": 0.01}

    async def build_snapshot_for_symbol(self, _db: Session, symbol: str) -> MarketSnapshot:
        return MarketSnapshot(
            signal_symbol=symbol,
            market_data_symbol=symbol,
            execution_symbol=symbol,
            market_data_provider="binance",
            latest_price=1.085,
            rsi=55.0,
            position_quantity=0.0,
            suggested_action="HOLD",
            strategy_vote_action="HOLD",
            rules=SymbolRules(
                symbol=symbol,
                base_asset="EUR",
                quote_asset="USD",
                step_size=0.01,
                min_qty=0.01,
                min_notional=10.0,
            ),
        )


def test_saved_settings_survive_a_new_settings_object(tmp_path) -> None:
    file_path = tmp_path / "trading_settings.json"
    settings = Settings(trading_settings_path=str(file_path))
    saved = save_payload(
        settings,
        {
            "use_auto_exit_plan": False,
            "break_even_r": 1.5,
            "partial_target_r": 3.0,
            "partial_fraction": 0.25,
            "trailing_distance_r": 0.75,
            "maximum_holding_minutes": 240,
            "trailing_mode": "atr",
            "trend_break_exit_enabled": True,
        },
    )
    assert saved["use_auto_exit_plan"] is False
    assert saved["break_even_r"] == 1.5
    assert settings.use_auto_exit_plan is False
    assert settings.trailing_mode == "atr"
    assert settings.trend_break_exit_enabled is True
    assert file_path.exists()

    fresh = Settings(trading_settings_path=str(file_path))
    assert fresh.break_even_r == 1.0
    apply_saved(fresh)
    assert current_payload(fresh) == saved
    assert current_payload(fresh)["maximum_holding_minutes"] == 240


def test_invalid_values_are_rejected() -> None:
    settings = Settings(trading_settings_path="")
    base = current_payload(settings)
    for bad in (
        {"break_even_r": 0},
        {"partial_fraction": 1},
        {"trailing_distance_r": -1},
        {"maximum_holding_minutes": 0},
        {"trailing_mode": "sqrt"},
        {"break_even_r": "not a number"},
    ):
        try:
            save_payload(settings, bad)
        except TradingSettingsError:
            pass
        else:
            raise AssertionError(f"Accepted bad values: {bad}")
    assert current_payload(settings) == base


def _signed_in_client(db: Session):
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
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
    return client, signed_in.json()["csrf_token"], app


def test_settings_page_saves_and_updates_running_settings(tmp_path) -> None:
    db, _ = _database()
    client, token, app = _signed_in_client(db)
    original = app.state.settings
    try:
        app.state.settings = original.model_copy(update={"trading_settings_path": str(tmp_path / "settings.json")})
        page = client.get("/ui/trading-settings")
        assert page.status_code == 200, page.text[:400]
        assert "Trade management" in page.text
        assert "Save settings" in page.text
        assert "Device alerts" in page.text
        assert "data-push-panel" in page.text
        assert "use-auto-exit-plan" in page.text
        assert "/ui/trading-settings" in client.get("/ui/command-center").text

        payload = {
            "use_auto_exit_plan": False,
            "break_even_r": 1.2,
            "partial_target_r": 2.4,
            "partial_fraction": 0.4,
            "trailing_distance_r": 0.8,
            "maximum_holding_minutes": 600,
            "trailing_mode": "r",
            "trend_break_exit_enabled": False,
        }
        assert client.post("/api/trading-settings", json=payload).status_code == 403
        answer = client.post("/api/trading-settings", json=payload, headers={"X-CSRF-Token": token})
        assert answer.status_code == 200, answer.text[:300]
        assert answer.json()["settings"]["partial_fraction"] == 0.4
        assert answer.json()["settings"]["use_auto_exit_plan"] is False
        assert app.state.settings.use_auto_exit_plan is False
        assert app.state.settings.break_even_r == 1.2
        assert app.state.settings.maximum_holding_minutes == 600
        assert (tmp_path / "settings.json").exists()

        bad = dict(payload, partial_fraction=1.0)
        refused = client.post("/api/trading-settings", json=bad, headers={"X-CSRF-Token": token})
        assert refused.status_code == 400
        assert "partial_fraction" in refused.json()["detail"]
        assert client.get("/api/trading-settings").json()["settings"]["partial_fraction"] == 0.4
    finally:
        app.state.settings = original
        client.__exit__(None, None, None)
        db.close()
