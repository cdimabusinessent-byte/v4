"""User live strategy Phase 3: worker, preview, order gate, downgrade block.

Covers docs/USER_STRATEGY_ON_MT5_PLAN.md Phase 3:

* worker and preview settings load the active user live config for the profile;
* strategy names and parameters reach StrategyEngine;
* Trade and ExecutionRequest carry strategy_config_id;
* the plan gate and demo or real account check run before a live order sends;
* a downgrade cancels queued live orders and writes a tenant notice;
* an inactive bound user live config does not fall back to the Beacon default.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.models import (
    Base,
    ExecutionRequest,
    Mt5ExecutionJob,
    Mt5Profile,
    Mt5WorkerLease,
    StrategyConfig,
    Tenant,
    TenantAuditEvent,
    TenantEntitlement,
    TenantNotification,
    Trade,
)
from app.services.binance import SymbolRules
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.plans import apply_plan
from app.services.strategy_configs import StrategyConfigService
from app.services.strategy_runtime import (
    enforce_user_live_order_gate,
    profile_live_runtime_update,
    strategy_parameters_from_settings,
)
from app.services.tenancy import MT5_TRADE_MODE_CONTEST, MT5_TRADE_MODE_DEMO, MT5_TRADE_MODE_REAL, TenantScope
from app.services.trading import TradingService

TENANT_ID = "live-phase3"
_TEST_KEY = Fernet.generate_key().decode()


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(Tenant(id=TENANT_ID, name="Live Phase 3", status="ACTIVE"))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def scope() -> TenantScope:
    return TenantScope(tenant_id=TENANT_ID, actor_user_id=1, role="OWNER")


def _settings(**overrides) -> Settings:
    values = {
        "mt5_profile_encryption_key": _TEST_KEY,
        "enabled_strategies": "trend-following,breakout",
        "mt5_execution_mode": "direct",
        "execution_provider": "mt5",
        "market_data_provider": "mt5",
        "mt5_symbol": "EURUSD",
        "dry_run": False,
        "live_trading_enabled": True,
    }
    values.update(overrides)
    return Settings(**values)


def _paid_entitlement(db, *, live_allowed: bool = True, features: list[str] | None = None) -> TenantEntitlement:
    row = db.get(TenantEntitlement, TENANT_ID)
    if row is None:
        row = TenantEntitlement(tenant_id=TENANT_ID)
        db.add(row)
    row.plan_code = "TRADER" if live_allowed else "PAPER"
    row.status = "ACTIVE"
    row.live_execution_allowed = live_allowed
    row.features_json = json.dumps(features if features is not None else ["exec.live"])
    db.commit()
    return row


def _profile(db, label: str = "Demo profile", *, login: int = 424242, mode: int = MT5_TRADE_MODE_DEMO) -> Mt5Profile:
    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label=label,
        login=login,
        password_encrypted=Fernet(_TEST_KEY.encode()).encrypt(b"pw").decode(),
        server="Demo-Server",
        symbols_csv="EURUSD",
        volume_lots=0.01,
        is_active=True,
        last_connection_ok=True,
        verified_trade_mode=mode,
        verified_login=login,
        verified_server="Demo-Server",
    )
    db.add(profile)
    db.commit()
    return profile


def _activate_live(db, service: StrategyConfigService, scope: TenantScope, profile: Mt5Profile, *, parameters=None) -> dict:
    created = service.create_user_live_config(
        db,
        scope,
        name="My live breakout",
        strategy_names=["breakout"],
        parameters=parameters or {"breakout": {"lookback": 55}},
    )
    return service.activate_user_live_config(db, scope, created["id"], profile.id)


class _FakeClient:
    def __init__(self, settings, *, account: dict | None = None):
        self.settings = settings
        self._account = account or {
            "login": 424242,
            "server": "Demo-Server",
            "trade_mode": MT5_TRADE_MODE_DEMO,
            "balance": 1000.0,
            "equity": 1000.0,
        }
        self.orders_sent = 0
        self.account_checks = 0

    async def get_account_info(self) -> dict:
        self.account_checks += 1
        return dict(self._account)

    async def place_market_buy(self, symbol, volume, stop_loss=None, take_profit=None, client_order_id=None):
        self.orders_sent += 1
        return {"retcode": 10009, "order": 1, "deal": 2, "volume": float(volume), "price": 1.1}

    async def place_market_sell(self, symbol, volume, stop_loss=None, take_profit=None, client_order_id=None):
        self.orders_sent += 1
        return {"retcode": 10009, "order": 1, "deal": 2, "volume": float(volume), "price": 1.1}

    async def get_symbol_market_state(self, symbol):
        return {"bid": 1.1, "ask": 1.1001}


def _audit_actions(db, config_id: int) -> list[str]:
    rows = db.scalars(
        select(TenantAuditEvent)
        .where(
            TenantAuditEvent.tenant_id == TENANT_ID,
            TenantAuditEvent.resource_type == "STRATEGY_CONFIG",
            TenantAuditEvent.resource_id == str(config_id),
        )
        .order_by(TenantAuditEvent.id.asc())
    ).all()
    return [row.action for row in rows]


def _rules() -> SymbolRules:
    return SymbolRules(
        symbol="EURUSD",
        base_asset="EUR",
        quote_asset="USD",
        step_size=Decimal("0.01"),
        min_qty=Decimal("0.01"),
        min_notional=Decimal("1.0"),
    )


def _snapshot(strategy_config_id: int | None = None) -> MarketSnapshot:
    return MarketSnapshot(
        signal_symbol="EURUSD",
        market_data_symbol="EURUSD",
        execution_symbol="EURUSD",
        market_data_provider="mt5",
        latest_price=1.1,
        rsi=50.0,
        position_quantity=0.01,
        suggested_action="BUY",
        rules=_rules(),
        strategy_config_id=strategy_config_id,
        confidence=0.8,
        stop_loss=1.09,
        take_profit=1.11,
        regime="trend",
        strategy_names=["breakout"],
        strategy_details=[{"name": "breakout", "action": "BUY", "confidence": 0.8}],
        strategy_weights={"breakout": 1.0},
    )


def _queue_job(db, settings: Settings, client: _FakeClient, profile: Mt5Profile, *, config_id: int):
    """Queue a user live BUY job and link an execution request and trade."""
    scope = TenantScope(tenant_id=TENANT_ID)
    execution_service = Mt5ExecutionService(
        settings, mt5_client=client, mt5_client_factory=lambda s: client
    )
    request = ExecutionRequest(
        tenant_id=TENANT_ID,
        account_scope="mt5:424242:demo-server",
        idempotency_key=f"idem-{config_id}-{datetime.now(UTC).timestamp()}",
        client_order_id=f"client-{config_id}-{datetime.now(UTC).timestamp()}",
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="BUY",
        status="PENDING",
        strategy_config_id=config_id,
    )
    db.add(request)
    db.commit()
    queued = execution_service._queue_job(
        db,
        owner_id=TENANT_ID,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="BUY",
        volume=Decimal("0.01"),
        stop_loss=1.09,
        take_profit=1.11,
        client_order_id=request.client_order_id,
        execution_request_id=request.id,
    )
    trade = Trade(
        tenant_id=TENANT_ID,
        symbol="EURUSD",
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        side="BUY",
        quantity=0.01,
        price=1.1,
        quote_amount=1.1,
        rsi_value=50.0,
        signal="BUY",
        status="QUEUED",
        exchange_order_id=f"queue-job-{queued['job_id']}",
        strategy_config_id=config_id,
        strategy_weights="{}",
        reconciliation_status="QUEUED",
    )
    db.add(trade)
    db.add(
        Mt5WorkerLease(
            tenant_id=TENANT_ID,
            profile_id=profile.id,
            worker_id="worker-1",
            fencing_token=1,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    db.commit()
    return execution_service, request, queued, trade


# ------------------------------------------------------- worker and preview settings


def test_worker_and_preview_load_active_user_live_config_with_parameters(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    service.ensure_beacon_default(db, scope)
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)

    update = profile_live_runtime_update(db, TENANT_ID, profile.id)
    assert update["strategy_config_id"] == configured["id"]
    assert update["strategy_config_track"] == "user_live"
    assert update["enabled_strategies"] == "breakout"
    assert json.loads(update["strategy_parameters_json"]) == {"breakout": {"lookback": 55.0}}

    profile_service = Mt5ProfileService(_settings())
    worker_settings = profile_service.build_worker_settings(db, profile.id, scope)
    assert worker_settings.strategy_config_id == configured["id"]
    assert worker_settings.strategy_config_track == "user_live"
    assert worker_settings.enabled_strategies == "breakout"
    assert strategy_parameters_from_settings(worker_settings) == {"breakout": {"lookback": 55.0}}

    engine = TradingService(worker_settings).strategy_engine
    assert engine.active_strategy_names == ["breakout"]
    assert engine.strategy_parameters == {"breakout": {"lookback": 55.0}}

    preview_settings, serialized = profile_service.build_preview_settings_from_profile(db, profile.id, scope)
    assert serialized["id"] == profile.id
    assert preview_settings.strategy_config_id == configured["id"]
    assert preview_settings.strategy_config_track == "user_live"
    assert preview_settings.enabled_strategies == "breakout"
    preview_engine = TradingService(preview_settings).strategy_engine
    assert preview_engine.active_strategy_names == ["breakout"]
    assert preview_engine.strategy_parameters == {"breakout": {"lookback": 55.0}}


def test_profile_without_user_live_config_keeps_the_beacon_default(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    default = service.ensure_beacon_default(db, scope)
    profile = _profile(db, "Default profile")

    update = profile_live_runtime_update(db, TENANT_ID, profile.id)
    assert update["strategy_config_id"] == default["id"]
    assert update["strategy_config_track"] == "beacon_default"

    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    assert worker_settings.strategy_config_id == default["id"]
    assert worker_settings.strategy_config_track == "beacon_default"


def test_inactive_bound_user_live_config_does_not_fall_back_to_beacon_default(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    service.ensure_beacon_default(db, scope)
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    service.deactivate_user_live_config(db, scope, configured["id"], reason="user_off")

    update = profile_live_runtime_update(db, TENANT_ID, profile.id)
    assert update["strategy_config_id"] == configured["id"]
    assert update["strategy_config_track"] == "user_live"

    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    assert worker_settings.strategy_config_id == configured["id"]
    assert worker_settings.strategy_config_track == "user_live"


# ------------------------------------------------------- Trade and ExecutionRequest tagging


async def test_live_trade_and_execution_request_carry_strategy_config_id(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings(dry_run=True)).build_worker_settings(db, profile.id, scope)

    trading = TradingService(worker_settings, mt5_client=_FakeClient(worker_settings))
    trade = await trading.execution.execute_buy(db, _snapshot(None))

    assert trade.strategy_config_id == configured["id"]
    request = db.scalar(select(ExecutionRequest).where(ExecutionRequest.action == "BUY"))
    assert request is not None
    assert request.strategy_config_id == configured["id"]


# ------------------------------------------------------- order gate


async def test_plan_gate_refuses_direct_order_and_halts_config(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)

    # Plan loses live execution while the config row still looks active.
    entitlement = db.get(TenantEntitlement, TENANT_ID)
    entitlement.live_execution_allowed = False
    entitlement.features_json = json.dumps(["exec.paper"])
    db.add(entitlement)
    db.commit()

    client = _FakeClient(worker_settings)
    execution = Mt5ExecutionService(worker_settings, mt5_client=client)
    with pytest.raises(PermissionError, match="Plan gate refused"):
        await execution.place_market_buy(
            db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="gate-1"
        )

    assert client.orders_sent == 0
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert "Plan gate refused" in (row.live_disabled_reason or "")
    assert _audit_actions(db, configured["id"])[-1] == "STRATEGY_CONFIG_DEACTIVATED"
    assert db.scalars(select(Mt5ExecutionJob)).all() == []


async def test_account_check_refuses_contest_account_and_halts_config(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db, mode=MT5_TRADE_MODE_CONTEST)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)

    client = _FakeClient(worker_settings, account={
        "login": 424242, "server": "Demo-Server", "trade_mode": MT5_TRADE_MODE_CONTEST,
    })
    execution = Mt5ExecutionService(worker_settings, mt5_client=client)
    with pytest.raises(PermissionError, match="demo or real accounts only"):
        await execution.place_market_buy(
            db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="gate-2"
        )

    assert client.orders_sent == 0
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert "demo or real accounts only" in (row.live_disabled_reason or "")


async def test_direct_mode_uses_fresh_account_not_stored_facts(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    # Stored facts look clean (demo), but the fresh terminal login is contest.
    profile = _profile(db, mode=MT5_TRADE_MODE_DEMO)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings, account={
        "login": 424242, "server": "Demo-Server", "trade_mode": MT5_TRADE_MODE_CONTEST,
    })
    execution = Mt5ExecutionService(worker_settings, mt5_client=client)

    with pytest.raises(PermissionError, match="demo or real accounts only"):
        await execution.place_market_buy(
            db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="direct-fresh-1"
        )

    assert client.account_checks == 1
    assert client.orders_sent == 0
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert "demo or real accounts only" in (row.live_disabled_reason or "")


async def test_real_account_passes_the_gate(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db, mode=MT5_TRADE_MODE_REAL)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings, account={
        "login": 424242, "server": "Demo-Server", "trade_mode": MT5_TRADE_MODE_REAL,
    })

    reason = enforce_user_live_order_gate(
        db,
        scope,
        profile,
        configured["id"],
        config_track="user_live",
        fresh_account=client._account,
    )
    assert reason is None

    execution = Mt5ExecutionService(worker_settings, mt5_client=client)
    result = await execution.place_market_buy(
        db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="gate-3"
    )
    assert result["retcode"] == 10009
    assert client.orders_sent == 1


async def test_queued_job_refused_before_send_when_plan_gate_fails(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings)
    execution_service, request, queued, trade = _queue_job(db, worker_settings, client, profile, config_id=configured["id"])

    # Plan becomes read-only without the downgrade helper running.
    entitlement = db.get(TenantEntitlement, TENANT_ID)
    entitlement.status = "READ_ONLY"
    db.add(entitlement)
    db.commit()

    profile_service = Mt5ProfileService(_settings(), mt5_client_factory=lambda s: client)
    result = await execution_service.process_next_job(
        db,
        worker_settings,
        profile_service=profile_service,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=1,
    )

    assert result is not None
    assert result["status"] == "CANCELLED"
    assert "Plan gate refused" in result["error"]
    assert client.orders_sent == 0
    # The re-check runs once, after the worker loads runtime settings and the
    # fresh terminal account facts.
    assert client.account_checks == 1
    job = db.get(Mt5ExecutionJob, queued["job_id"])
    assert job.status == "CANCELLED"
    db.refresh(request)
    db.refresh(trade)
    assert request.status == "FAILED"
    assert trade.status == "FAILED"
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert _audit_actions(db, configured["id"])[-1] == "STRATEGY_CONFIG_DEACTIVATED"


async def test_queued_job_refused_when_fresh_account_does_not_match(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings, account={
        "login": 999999, "server": "Other-Server", "trade_mode": MT5_TRADE_MODE_DEMO,
    })
    execution_service, request, queued, _trade = _queue_job(db, worker_settings, client, profile, config_id=configured["id"])

    profile_service = Mt5ProfileService(_settings(), mt5_client_factory=lambda s: client)
    result = await execution_service.process_next_job(
        db,
        worker_settings,
        profile_service=profile_service,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=1,
    )

    assert result is not None
    assert result["status"] == "CANCELLED"
    assert "Account check refused" in result["error"]
    assert client.orders_sent == 0
    job = db.get(Mt5ExecutionJob, queued["job_id"])
    assert job.status == "CANCELLED"
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"


# ------------------------------------------------------- downgrade blocks queued orders


def test_downgrade_blocks_queued_live_orders_and_writes_a_tenant_notice(db, scope):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings)
    _execution_service, request, queued, trade = _queue_job(
        db, worker_settings, client, profile, config_id=configured["id"]
    )

    apply_plan(db, TENANT_ID, "PAPER")
    db.commit()

    job = db.get(Mt5ExecutionJob, queued["job_id"])
    assert job.status == "CANCELLED"
    assert "plan_downgrade" in (job.error or "")
    db.refresh(request)
    db.refresh(trade)
    assert request.status == "FAILED"
    assert trade.status == "FAILED"

    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert row.live_disabled_reason == "plan_downgrade"

    blocked_events = db.scalars(
        select(TenantAuditEvent).where(
            TenantAuditEvent.tenant_id == TENANT_ID,
            TenantAuditEvent.action == "MT5_ORDER_BLOCKED",
        )
    ).all()
    assert len(blocked_events) == 1
    details = json.loads(blocked_events[0].details_json)
    assert details["strategy_config_id"] == configured["id"]
    assert details["reason"] == "plan_downgrade"

    notices = db.scalars(
        select(TenantNotification).where(TenantNotification.tenant_id == TENANT_ID)
    ).all()
    assert len(notices) == 1
    assert "Live strategy stopped" in notices[0].title
    assert "queued live order" in notices[0].body


def test_after_downgrade_worker_does_not_fall_back_and_next_order_is_refused(db, scope):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)

    apply_plan(db, TENANT_ID, "PAPER")
    db.commit()

    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    assert worker_settings.strategy_config_id == configured["id"]
    assert worker_settings.strategy_config_track == "user_live"

    client = _FakeClient(worker_settings)
    execution = Mt5ExecutionService(worker_settings, mt5_client=client)
    with pytest.raises(PermissionError, match="not active"):
        import asyncio

        asyncio.run(
            execution.place_market_buy(
                db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="after-downgrade"
            )
        )
    assert client.orders_sent == 0


# ------------------------------------------------------- exit handling and real queue path


async def test_queue_path_gates_entry_before_job_is_queued(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)

    # The web/base settings carry no strategy config. The gate must still find
    # the profile's real user live config before the job row is created.
    queue_settings = _settings(mt5_execution_mode="queue")
    assert queue_settings.strategy_config_id is None
    entitlement = db.get(TenantEntitlement, TENANT_ID)
    entitlement.live_execution_allowed = False
    entitlement.features_json = json.dumps(["exec.paper"])
    db.add(entitlement)
    db.commit()

    client = _FakeClient(queue_settings)
    execution = Mt5ExecutionService(
        queue_settings, mt5_client=client, mt5_client_factory=lambda s: client
    )
    with pytest.raises(PermissionError, match="Plan gate refused"):
        await execution.place_market_buy(
            db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="queue-gate-1"
        )

    assert db.scalars(select(Mt5ExecutionJob)).all() == []
    assert client.orders_sent == 0
    row = db.get(StrategyConfig, configured["id"])
    assert row.status == "inactive"
    assert _audit_actions(db, configured["id"])[-1] == "STRATEGY_CONFIG_DEACTIVATED"


async def test_queue_path_creates_job_when_user_live_gate_passes(db, scope):
    _paid_entitlement(db)
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    queue_settings = _settings(mt5_execution_mode="queue")
    client = _FakeClient(queue_settings)
    execution = Mt5ExecutionService(
        queue_settings, mt5_client=client, mt5_client_factory=lambda s: client
    )

    queued = await execution.place_market_buy(
        db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="queue-ok-1"
    )

    assert queued["status"] == "QUEUED"
    job = db.get(Mt5ExecutionJob, queued["job_id"])
    assert job is not None
    assert job.action == "BUY"
    assert db.get(StrategyConfig, configured["id"]).status == "active"


async def test_sell_exit_is_not_blocked_for_user_live_config(db, scope):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)

    # Downgrade stops entries. A position-closing SELL must still be allowed.
    apply_plan(db, TENANT_ID, "PAPER")
    db.commit()

    client = _FakeClient(worker_settings)
    execution = Mt5ExecutionService(worker_settings, mt5_client=client)
    result = await execution.place_market_sell(
        db, "EURUSD", Decimal("0.01"), owner_id=TENANT_ID, client_order_id="exit-sell-1"
    )

    assert result["retcode"] == 10009
    assert client.orders_sent == 1


async def test_downgrade_blocks_entry_jobs_but_keeps_exit_jobs_and_runs_them(db, scope):
    apply_plan(db, TENANT_ID, "TRADER")
    db.commit()
    service = StrategyConfigService(_settings())
    profile = _profile(db)
    configured = _activate_live(db, service, scope, profile)
    worker_settings = Mt5ProfileService(_settings()).build_worker_settings(db, profile.id, scope)
    client = _FakeClient(worker_settings)
    execution_service, _request, buy_queued, _trade = _queue_job(
        db, worker_settings, client, profile, config_id=configured["id"]
    )
    sell_queued = execution_service._queue_job(
        db,
        owner_id=TENANT_ID,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="SELL",
        volume=Decimal("0.01"),
        stop_loss=None,
        take_profit=None,
        client_order_id="exit-sell-queued",
        execution_request_id=None,
    )
    close_queued = execution_service._queue_job(
        db,
        owner_id=TENANT_ID,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="CLOSE_LONG",
        volume=Decimal("0.01"),
        stop_loss=None,
        take_profit=None,
        client_order_id="exit-close-queued",
        execution_request_id=None,
        position_ticket=123,
    )

    apply_plan(db, TENANT_ID, "PAPER")
    db.commit()

    assert db.get(Mt5ExecutionJob, buy_queued["job_id"]).status == "CANCELLED"
    assert db.get(Mt5ExecutionJob, sell_queued["job_id"]).status == "QUEUED"
    assert db.get(Mt5ExecutionJob, close_queued["job_id"]).status == "QUEUED"

    # The queued SELL exit still runs after the downgrade.
    profile_service = Mt5ProfileService(_settings(), mt5_client_factory=lambda s: client)
    result = await execution_service.process_next_job(
        db,
        worker_settings,
        profile_service=profile_service,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=1,
    )
    assert result is not None
    assert result.get("retcode") == 10009
    assert client.orders_sent == 1
    assert db.get(Mt5ExecutionJob, sell_queued["job_id"]).status == "FILLED"
