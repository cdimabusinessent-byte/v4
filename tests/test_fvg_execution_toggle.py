from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.main import create_app, get_db, get_trading_service
from app.models import Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.bot_runtime import (
    load_fvg_execution_state,
    save_fvg_execution_state,
)

EMAIL = "fvgowner@example.com"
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


def test_fvg_execution_toggle_persists_across_restart(tmp_path) -> None:
    file_path = tmp_path / "fvg_execution.json"
    settings = Settings(fvg_execution_state_path=str(file_path))
    assert load_fvg_execution_state(settings) is False

    save_fvg_execution_state(settings, True)
    assert file_path.exists()

    fresh = Settings(fvg_execution_state_path=str(file_path))
    assert load_fvg_execution_state(fresh) is True

    save_fvg_execution_state(fresh, False)
    assert load_fvg_execution_state(Settings(fvg_execution_state_path=str(file_path))) is False


def test_fvg_execution_endpoint_requires_authentication() -> None:
    db, _ = _database()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_trading_service] = lambda: FakeTradingService()
    with TestClient(app) as client:
        assert client.get("/api/fvg-sell-setup/execution").status_code == 401
        assert client.post("/api/fvg-sell-setup/execution", json={"enabled": True}).status_code == 401
    db.close()


def test_fvg_execution_endpoint_requires_csrf() -> None:
    db, _ = _database()
    client, token, app = _signed_in_client(db)
    try:
        assert client.get("/api/fvg-sell-setup/execution").status_code == 200

        # A write without the CSRF token is refused.
        assert client.post("/api/fvg-sell-setup/execution", json={"enabled": True}).status_code == 403

        answer = client.post(
            "/api/fvg-sell-setup/execution",
            json={"enabled": True},
            headers={"X-CSRF-Token": token},
        )
        assert answer.status_code == 200, answer.text[:300]
        assert answer.json()["enabled"] is True

        answer2 = client.post(
            "/api/fvg-sell-setup/execution",
            json={"enabled": False},
            headers={"X-CSRF-Token": token},
        )
        assert answer2.status_code == 200, answer2.text[:300]
        assert answer2.json()["enabled"] is False
    finally:
        client.__exit__(None, None, None)
        db.close()
