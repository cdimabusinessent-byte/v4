"""Algo trading status tests (TODO item 4)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import Base, Mt5Profile, Tenant
from app.schemas import Mt5ProfileCreateRequest
from app.services import mt5 as mt5_module
from app.services.mt5 import Mt5TradingClient
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_TEST_KEY = Fernet.generate_key().decode()


@pytest.fixture()
def db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _settings() -> Settings:
    return Settings(mt5_profile_encryption_key=_TEST_KEY)


def _scope() -> TenantScope:
    return TenantScope(tenant_id="tenant-a", actor_user_id=1, role="OWNER")


def _setup_profile(db, *, trade_allowed: bool | None = None) -> Mt5Profile:
    db.add(Tenant(id="tenant-a", name="A"))
    profile = Mt5Profile(
        tenant_id="tenant-a",
        label="P",
        login=42424242,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server="Demo-Server",
        symbols_csv="EURUSD",
        volume_lots=0.01,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


class _FakeClient:
    def __init__(self, settings, *, trade_allowed: bool | None = True, fail: bool = False):
        self.settings = settings
        self._trade_allowed = trade_allowed
        self._fail = fail

    async def get_account_info(self) -> dict:
        return {
            "login": 42424242,
            "server": "Demo-Server",
            "trade_mode": 0,
            "balance": 1000.0,
            "equity": 1000.0,
        }

    async def get_terminal_info(self) -> dict:
        if self._fail:
            raise RuntimeError("terminal down")
        return {"trade_allowed": self._trade_allowed, "connected": True}


class _FakeMt5Lib:
    def __init__(self, payload: dict):
        self.payload = payload
        self.shutdowns = 0

    def initialize(self, **kwargs: object) -> bool:
        return True

    def shutdown(self) -> None:
        self.shutdowns += 1

    def last_error(self) -> tuple[int, str]:
        return (0, "ok")

    def terminal_info(self):
        return SimpleNamespace(_asdict=lambda: dict(self.payload))


def test_terminal_info_returns_trade_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    lib = _FakeMt5Lib({"trade_allowed": False, "connected": True})
    monkeypatch.setattr(mt5_module, "mt5", lib)
    client = Mt5TradingClient(_settings())

    info = asyncio.run(client.get_terminal_info())

    assert info["trade_allowed"] is False
    assert lib.shutdowns == 1


def test_saved_profile_test_stores_algo_trading_on(db) -> None:
    profile = _setup_profile(db)
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, trade_allowed=True)
    )

    result = asyncio.run(service.test_saved_profile(db, profile.id, _scope()))

    assert result["ok"] is True
    assert result["algo_trading_enabled"] is True
    assert result["profile"]["algo_trading_enabled"] is True
    db.refresh(profile)
    assert profile.algo_trading_enabled is True


def test_saved_profile_test_stores_algo_trading_off(db) -> None:
    profile = _setup_profile(db)
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, trade_allowed=False)
    )

    result = asyncio.run(service.test_saved_profile(db, profile.id, _scope()))

    assert result["ok"] is True
    db.refresh(profile)
    assert profile.algo_trading_enabled is False
    assert result["profile"]["algo_trading_enabled"] is False


def test_saved_profile_test_uses_unknown_when_terminal_info_fails(db) -> None:
    profile = _setup_profile(db)
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, fail=True)
    )

    result = asyncio.run(service.test_saved_profile(db, profile.id, _scope()))

    assert result["ok"] is True
    assert result["algo_trading_enabled"] is None
    db.refresh(profile)
    assert profile.algo_trading_enabled is None


def test_test_connection_reports_algo_trading(db) -> None:
    _setup_profile(db)
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, trade_allowed=True)
    )
    payload = Mt5ProfileCreateRequest(
        label="P",
        login=42424242,
        password="pw",
        server="Demo-Server",
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
    )

    result = asyncio.run(service.test_connection(payload))

    assert result["ok"] is True
    assert result["algo_trading_enabled"] is True


def test_refresh_algo_trading_status_updates_the_profile(db) -> None:
    profile = _setup_profile(db)
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, trade_allowed=False)
    )

    result = asyncio.run(service.refresh_algo_trading_status(db, profile.id, _scope()))

    assert result["algo_trading_enabled"] is False
    db.refresh(profile)
    assert profile.algo_trading_enabled is False

    # Switching the terminal state updates the stored value again.
    service = Mt5ProfileService(
        _settings(), mt5_client_factory=lambda s: _FakeClient(s, trade_allowed=True)
    )
    result = asyncio.run(service.refresh_algo_trading_status(db, profile.id, _scope()))
    assert result["algo_trading_enabled"] is True


def test_migration_000062_upgrades_and_downgrades_on_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_algo.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")

    command.upgrade(config, "20261229_000061_fvg_sell_setup_toggle")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    columns = {column["name"] for column in inspect(engine).get_columns("mt5_profiles")}
    assert "algo_trading_enabled" not in columns

    command.upgrade(config, "20261229_000062_mt5_profile_algo_trading")
    columns = {column["name"] for column in inspect(engine).get_columns("mt5_profiles")}
    assert "algo_trading_enabled" in columns

    command.downgrade(config, "20261229_000061_fvg_sell_setup_toggle")
    columns = {column["name"] for column in inspect(engine).get_columns("mt5_profiles")}
    assert "algo_trading_enabled" not in columns
    engine.dispose()
