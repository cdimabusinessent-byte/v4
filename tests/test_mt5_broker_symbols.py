"""Broker symbol auto-fetch tests.

After a successful MT5 login, Beacon should fill the profile's symbols and
primary symbol from the broker's symbol list. Manual entry stays as the
fallback when MT5 is unavailable.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import Base, Mt5Profile, Tenant, TenantEntitlement
from app.services import mt5 as mt5_module
from app.services.mt5 import Mt5TradingClient
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import TenantScope, set_database_tenant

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


def _tenant(db, sample: str = "t1") -> TenantScope:
    db.add(Tenant(id=sample, name=sample.upper()))
    db.add(TenantEntitlement(tenant_id=sample, plan_code="PAPER", live_execution_allowed=False))
    db.commit()
    return TenantScope(tenant_id=sample, actor_user_id=1, role="OWNER")


def _profile(db, sample: str, *, symbols_csv: str = "EURUSD", active: bool = True) -> Mt5Profile:
    set_database_tenant(db, sample)
    profile = Mt5Profile(
        tenant_id=sample,
        label="P",
        login=42424242,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server="Demo-Server",
        symbols_csv=symbols_csv,
        volume_lots=0.01,
        is_active=active,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


def _account() -> dict:
    return {"login": 42424242, "server": "Demo-Server", "trade_mode": 0, "balance": 1000.0, "equity": 1000.0}


class _FakeClient:
    def __init__(self, settings, *, symbols=None, fail_symbols=False):
        self.settings = settings
        self._symbols = symbols
        self._fail_symbols = fail_symbols

    async def get_account_info(self) -> dict:
        return _account()

    async def get_active_positions_count(self) -> int:
        return 0

    async def get_symbols(self) -> list[str]:
        if self._fail_symbols:
            raise RuntimeError("terminal down")
        return list(self._symbols or [])


@pytest.mark.asyncio
async def test_saved_profile_fills_symbols_and_keeps_manual_primary(db):
    scope = _tenant(db)
    profile = _profile(db, scope.tenant_id, symbols_csv="EURUSD")
    service = Mt5ProfileService(
        _settings(),
        mt5_client_factory=lambda s: _FakeClient(s, symbols=["GBPUSD", "EURUSD", "XAUUSD"]),
    )
    result = await service.test_saved_profile(db, profile.id, scope)
    assert result["ok"] is True
    db.refresh(profile)
    assert profile.symbols_csv == "EURUSD,GBPUSD,XAUUSD"
    assert result["profile"]["primary_symbol"] == "EURUSD"
    assert result["profile"]["symbols"] == ["EURUSD", "GBPUSD", "XAUUSD"]


@pytest.mark.asyncio
async def test_saved_profile_uses_first_broker_symbol_when_manual_primary_missing(db):
    scope = _tenant(db)
    profile = _profile(db, scope.tenant_id, symbols_csv="OLDPAIR")
    service = Mt5ProfileService(
        _settings(),
        mt5_client_factory=lambda s: _FakeClient(s, symbols=["GBPUSD", "EURUSD"]),
    )
    result = await service.test_saved_profile(db, profile.id, scope)
    assert result["ok"] is True
    db.refresh(profile)
    assert profile.symbols_csv == "GBPUSD,EURUSD"
    assert result["profile"]["primary_symbol"] == "GBPUSD"


@pytest.mark.asyncio
async def test_saved_profile_keeps_manual_symbols_when_mt5_symbol_fetch_fails(db):
    scope = _tenant(db)
    profile = _profile(db, scope.tenant_id, symbols_csv="EURUSD,GBPUSD")
    service = Mt5ProfileService(
        _settings(),
        mt5_client_factory=lambda s: _FakeClient(s, fail_symbols=True),
    )
    result = await service.test_saved_profile(db, profile.id, scope)
    assert result["ok"] is True
    db.refresh(profile)
    assert profile.symbols_csv == "EURUSD,GBPUSD"


@pytest.mark.asyncio
async def test_connection_returns_broker_symbols(db):
    scope = _tenant(db)
    _profile(db, scope.tenant_id)
    service = Mt5ProfileService(
        _settings(),
        mt5_client_factory=lambda s: _FakeClient(s, symbols=["GBPUSD", "EURUSD"]),
    )
    from app.schemas import Mt5ProfileCreateRequest

    payload = Mt5ProfileCreateRequest(
        label="P", login=42424242, password="pw", server="Demo-Server",
        primary_symbol="EURUSD", symbols=["EURUSD"],
    )
    result = await service.test_connection(payload)
    assert result["ok"] is True
    assert result["symbols"] == ["GBPUSD", "EURUSD"]


def test_klines_symbol_uses_broker_suffix():
    class _FakeMt5:
        def symbol_select(self, name, enable):
            return name == "BTCUSDTz"

        def last_error(self):
            return (-1, "not found")

        def symbols_get(self):
            return [
                SimpleNamespace(name="EURUSDz"),
                SimpleNamespace(name="BTCUSDTz"),
                SimpleNamespace(name="BTCUSDT"),
            ]

    client = Mt5TradingClient(_settings())
    assert client._select_klines_symbol(_FakeMt5(), "BTCUSDT") == "BTCUSDTz"


@pytest.mark.asyncio
async def test_mt5_client_get_symbols_filters_visible_and_selected(monkeypatch):
    class _FakeMt5:
        def initialize(self, **kwargs):
            return True

        def shutdown(self):
            return None

        def symbols_get(self):
            return [
                SimpleNamespace(name="EURUSD", visible=True, select=False, trade_mode=4),
                SimpleNamespace(name="HIDDEN", visible=False, select=False, trade_mode=4),
                SimpleNamespace(name="GBPUSD", visible=False, select=True, trade_mode=4),
                SimpleNamespace(name="EURUSD", visible=True, select=False, trade_mode=4),
            ]

    monkeypatch.setattr(mt5_module, "mt5", _FakeMt5())
    client = Mt5TradingClient(_settings())
    symbols = await client.get_symbols()
    assert symbols == ["EURUSD", "GBPUSD"]
