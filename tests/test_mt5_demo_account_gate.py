"""Demo-account gate tests (TODO item 18).

The free (PAPER) plan may use demo accounts only. MT5 reports the
account kind as one number: 0 demo, 1 contest, 2 real.

These tests prove:

* a real or contest account login is refused for a free-plan tenant;
* a demo account login is accepted and stores the proven facts;
* a paid tenant (live execution in its plan) is never blocked;
* a mismatched login or server is refused;
* an account with no proven kind is refused;
* the queued execution path blocks a job before any order sends when
  the proven facts are not demo, and sends when they are.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.models import Base, Mt5Profile, Tenant, TenantEntitlement
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.tenancy import (
    MT5_TRADE_MODE_CONTEST,
    MT5_TRADE_MODE_DEMO,
    MT5_TRADE_MODE_REAL,
    TenantScope,
    require_verified_demo_account,
    set_database_tenant,
)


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


from cryptography.fernet import Fernet

_TEST_KEY = Fernet.generate_key().decode()


def _settings() -> Settings:
    return Settings(mt5_profile_encryption_key=_TEST_KEY)


def _tenant(db, sample: str, *, live: bool) -> TenantScope:
    db.add(Tenant(id=sample, name=sample.upper()))
    db.add(
        TenantEntitlement(
            tenant_id=sample,
            plan_code="PAPER" if not live else "TRADER",
            live_execution_allowed=live,
        )
    )
    db.commit()
    return TenantScope(tenant_id=sample, actor_user_id=1, role="OWNER")


def _profile(db, sample: str, *, login: int = 42424242, server: str = "Demo-Server") -> Mt5Profile:
    set_database_tenant(db, sample)
    profile = Mt5Profile(
        tenant_id=sample,
        label="P",
        login=login,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server=server,
        symbols_csv="EURUSD",
        volume_lots=0.01,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return profile


class _FakeClient:
    """MT5 client stand-in. One process: never scans, never logs in."""

    def __init__(self, settings, *, account=None, fail=False):
        self.settings = settings
        self._account = account or {}
        self._fail = fail
        self.orders_sent = 0
        self.account_checks = 0

    async def get_account_info(self) -> dict:
        if self._fail:
            raise RuntimeError("terminal down")
        self.account_checks += 1
        return dict(self._account)

    async def place_market_buy(self, symbol, volume, stop_loss=None, take_profit=None, client_order_id=None):
        self.orders_sent += 1
        return {"retcode": 10009, "order": 1, "deal": 2}

    async def place_market_sell(self, symbol, volume, stop_loss=None, take_profit=None, client_order_id=None):
        self.orders_sent += 1
        return {"retcode": 10009, "order": 1, "deal": 2}


def _account(mode, login=42424242, server="Demo-Server"):
    return {
        "login": login,
        "server": server,
        "trade_mode": mode,
        "balance": 1000.0,
        "equity": 1000.0,
    }


# ---------------------------------------------------------------- gate rules


def test_gate_rejects_real_and_contest_for_free_plan(db):
    _tenant(db, "free1", live=False)
    profile = _profile(db, "free1")
    for mode in (MT5_TRADE_MODE_REAL, MT5_TRADE_MODE_CONTEST):
        with pytest.raises(PermissionError, match="demo accounts only"):
            require_verified_demo_account(db, "free1", profile, _account(mode))


def test_gate_accepts_demo_for_free_plan(db):
    _tenant(db, "free2", live=False)
    profile = _profile(db, "free2")
    require_verified_demo_account(db, "free2", profile, _account(MT5_TRADE_MODE_DEMO))


def test_gate_never_blocks_paid_plan(db):
    _tenant(db, "paid1", live=True)
    profile = _profile(db, "paid1")
    require_verified_demo_account(db, "paid1", profile, _account(MT5_TRADE_MODE_REAL))
    require_verified_demo_account(db, "paid1", profile, {})


def test_gate_rejects_mismatch_and_unproven(db):
    _tenant(db, "free3", live=False)
    profile = _profile(db, "free3")
    with pytest.raises(PermissionError):
        require_verified_demo_account(db, "free3", profile, _account(MT5_TRADE_MODE_DEMO, login=999))
    with pytest.raises(PermissionError):
        require_verified_demo_account(db, "free3", profile, _account(MT5_TRADE_MODE_DEMO, server="Other"))
    with pytest.raises(PermissionError):
        require_verified_demo_account(db, "free3", profile, {})
    with pytest.raises(PermissionError):
        require_verified_demo_account(db, "free3", profile, None)
    with pytest.raises(PermissionError):
        require_verified_demo_account(db, "free3", profile, {"trade_mode": "demo"})


# ---------------------------------------------------------------- saved profile


@pytest.mark.asyncio
async def test_saved_profile_stores_proven_facts_and_blocks_real(db):
    _tenant(db, "free4", live=False)
    profile = _profile(db, "free4")
    scope = TenantScope(tenant_id="free4", actor_user_id=1, role="OWNER")
    set_database_tenant(db, "free4")
    settings = _settings()

    def factory(account):
        return lambda s: _FakeClient(s, account=account)

    demo_service = Mt5ProfileService(settings, mt5_client_factory=factory(_account(MT5_TRADE_MODE_DEMO)))
    result = await demo_service.test_saved_profile(db, profile.id, scope)
    assert result["ok"] is True
    db.refresh(profile)
    assert profile.verified_trade_mode == MT5_TRADE_MODE_DEMO
    assert profile.verified_login == 42424242
    assert profile.verified_server == "Demo-Server"
    assert result["profile"]["verified_trade_mode_label"] == "demo"

    real_service = Mt5ProfileService(settings, mt5_client_factory=factory(_account(MT5_TRADE_MODE_REAL)))
    blocked = await real_service.test_saved_profile(db, profile.id, scope)
    assert blocked["ok"] is False
    assert "demo accounts only" in blocked["error"]
    # The blocked real login must not overwrite the proven demo facts.
    db.refresh(profile)
    assert profile.verified_trade_mode == MT5_TRADE_MODE_DEMO


# ---------------------------------------------------------------- queued execution


def _queue_and_lease(db, settings, client, sample, *, mode, live=False):
    _tenant(db, sample, live=live)
    profile = _profile(db, sample)
    profile.verified_trade_mode = mode
    profile.verified_login = 42424242
    profile.verified_server = "Demo-Server"
    db.add(profile)
    db.commit()

    scope = TenantScope(tenant_id=sample, actor_user_id=1, role="OWNER")
    set_database_tenant(db, sample)

    def factory(s):
        return client

    service = Mt5ExecutionService(settings, mt5_client_factory=factory)
    profile_service = Mt5ProfileService(settings, mt5_client_factory=factory)

    queued = service._queue_job(
        db,
        owner_id=sample,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="BUY",
        volume=Decimal("0.01"),
        stop_loss=None,
        take_profit=None,
        client_order_id=f"gate-{uuid4().hex[:8]}",
        execution_request_id=None,
    )
    assert queued["status"] == "QUEUED"

    from app.models import Mt5WorkerLease

    db.add(
        Mt5WorkerLease(
            tenant_id=sample,
            profile_id=profile.id,
            worker_id="worker-1",
            fencing_token=1,
            expires_at=datetime(2999, 1, 1, tzinfo=UTC),
        )
    )
    db.commit()
    return service, profile_service, scope, profile


@pytest.mark.asyncio
async def test_queued_job_blocked_before_order_when_not_demo(db):
    settings = _settings()
    client = _FakeClient(settings, account=_account(MT5_TRADE_MODE_REAL))
    service, profile_service, scope, profile = _queue_and_lease(
        db, settings, client, "free5", mode=MT5_TRADE_MODE_REAL
    )
    result = await service.process_next_job(
        db,
        settings,
        profile_service=profile_service,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=1,
    )
    assert result is not None
    assert result["status"] == "FAILED"
    assert "demo accounts only" in result["error"] or "does not permit live execution" in result["error"]
    assert client.orders_sent == 0


@pytest.mark.asyncio
async def test_queued_job_sends_when_demo_and_refreshes_facts(db):
    settings = _settings()
    client = _FakeClient(settings, account=_account(MT5_TRADE_MODE_DEMO))
    service, profile_service, scope, profile = _queue_and_lease(
        db, settings, client, "free6", mode=MT5_TRADE_MODE_DEMO, live=True
    )
    result = await service.process_next_job(
        db,
        settings,
        profile_service=profile_service,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=1,
    )
    assert result is not None
    assert client.orders_sent == 1
    assert result.get("retcode") == 10009
    assert client.account_checks >= 1
    db.refresh(profile)
    assert profile.verified_trade_mode == MT5_TRADE_MODE_DEMO


def test_profile_table_has_verified_columns(db):
    columns = {row["name"] for row in inspect(db.get_bind()).get_columns("mt5_profiles")}
    assert {"verified_trade_mode", "verified_login", "verified_server"} <= columns
