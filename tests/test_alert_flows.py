"""Focused tests that saved alert rules fire in their real flows."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.domain.trading.snapshots import MarketSnapshot
from app.models import Base, Tenant, TenantNotification, NotificationPreference
from app.models.intelligence import EconomicEvent, IntelligenceUserPreference
from app.models.notifications import AlertRule
from app.services.binance import SymbolRules
from app.services.intelligence.notifications import notify_high_impact_events
from app.models.intelligence import EconomicEvent
from app.services.tenancy import TenantScope
from app.services.trading import TradingService
from app.services import alert_rules as ar

from decimal import Decimal


def _db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)()


def _tenant(db, tenant_id: str) -> None:
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()


def _settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="EURUSD",
        market_data_provider="binance",
        enabled_strategies="",
        trade_amount_usdt=50,
        fee_rate=0.001,
        dry_run=True,
        ml_enabled=False,
    )


def _snapshot(price: float, action: str = "HOLD", confidence: float = 0.9) -> MarketSnapshot:
    return MarketSnapshot(
        signal_symbol="EURUSD",
        market_data_symbol="EURUSD",
        execution_symbol="EURUSD",
        market_data_provider="binance",
        latest_price=price,
        rsi=50.0,
        position_quantity=0.0,
        suggested_action=action,
        rules=SymbolRules(
            symbol="EURUSD",
            base_asset="EUR",
            quote_asset="USD",
            step_size=Decimal("0.00001"),
            min_qty=Decimal("0.00001"),
            min_notional=Decimal("1.00"),
        ),
        confidence=confidence,
    )


class FakeMarketData:
    async def get_klines(self, symbol, interval, limit):
        return []

    async def get_exchange_info(self, symbol):
        return None


class ExplodingBroker:
    async def place_market_buy(self, *a, **k):
        raise AssertionError("no broker calls")


@pytest.mark.asyncio
async def test_price_and_signal_alerts_fire_in_cycle():
    engine, db = _db()
    try:
        _tenant(db, "t1")
        scope = TenantScope(tenant_id="t1")
        ar.create_rule(db, scope, name="Price", alert_type="price", symbol="EURUSD",
                       condition={"operator": "above", "threshold": 1.0})
        ar.create_rule(db, scope, name="Signal", alert_type="signal", symbol="EURUSD",
                       condition={"direction": "BUY", "min_confidence": 0.5})

        service = TradingService(_settings(), binance_client=FakeMarketData(), mt5_client=ExplodingBroker())
        original = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            return _snapshot(price=1.2, action="BUY", confidence=0.9)

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore
        try:
            result = await service.run_cycle_for_symbol(db, "EURUSD")
        finally:
            TradingService.build_snapshot_for_symbol = original  # type: ignore

        assert result is not None
        notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == "t1")).all()
        kinds = {n.kind for n in notices}
        assert "PRICE_ALERT" in kinds
        assert "SIGNAL_ALERT" in kinds
    finally:
        db.close()


@pytest.mark.asyncio
async def test_cooldown_prevents_refire_in_cycle():
    engine, db = _db()
    try:
        _tenant(db, "t1")
        scope = TenantScope(tenant_id="t1")
        ar.create_rule(db, scope, name="Price", alert_type="price", symbol="EURUSD",
                       condition={"operator": "above", "threshold": 1.0}, cooldown_minutes=60)

        service = TradingService(_settings(), binance_client=FakeMarketData(), mt5_client=ExplodingBroker())
        original = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            return _snapshot(price=1.2, action="HOLD")

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore
        try:
            await service.run_cycle_for_symbol(db, "EURUSD")
            await service.run_cycle_for_symbol(db, "EURUSD")
        finally:
            TradingService.build_snapshot_for_symbol = original  # type: ignore

        notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == "t1")).all()
        assert len(notices) == 1
    finally:
        db.close()


@pytest.mark.asyncio
async def test_quiet_hours_snooze_price_alert_in_cycle():
    engine, db = _db()
    try:
        _tenant(db, "t1")
        scope = TenantScope(tenant_id="t1")
        from datetime import datetime, UTC, timedelta
        now = datetime.now(UTC)
        pref = NotificationPreference(
            tenant_id="t1",
            muted_categories="[]",
            quiet_hours_start=now.hour,
            quiet_hours_end=(now.hour + 2) % 24 or 1,
        )
        db.add(pref)
        db.commit()
        ar.create_rule(db, scope, name="Price", alert_type="price", symbol="EURUSD",
                       condition={"operator": "above", "threshold": 1.0})

        service = TradingService(_settings(), binance_client=FakeMarketData(), mt5_client=ExplodingBroker())
        original = TradingService.build_snapshot_for_symbol

        async def build_for_symbol(self_, db_, symbol, request_id=None, scope=None):
            return _snapshot(price=1.2, action="HOLD")

        TradingService.build_snapshot_for_symbol = build_for_symbol  # type: ignore
        try:
            await service.run_cycle_for_symbol(db, "EURUSD")
        finally:
            TradingService.build_snapshot_for_symbol = original  # type: ignore

        notice = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == "t1")).first()
        assert notice is not None
        assert notice.snoozed_until is not None
    finally:
        db.close()


def test_event_alert_fires_in_intelligence_flow():
    engine, db = _db()
    try:
        _tenant(db, "t1")
        scope = TenantScope(tenant_id="t1")
        ar.create_rule(db, scope, name="Event", alert_type="event",
                       condition={"event_type": "economic_event"})

        # Add preference enabling event notices.
        pref = IntelligenceUserPreference(tenant_id="t1", notify_events=True, min_importance="high")
        db.add(pref)
        db.commit()

        # Add a high-impact economic event scheduled now.
        from datetime import datetime, UTC
        ev = EconomicEvent(
            provider="manual",
            external_id="cpi-1",
            title="CPI Release",
            currency="USD",
            importance="high",
            scheduled_at=datetime.now(UTC),
        )
        db.add(ev)
        db.commit()

        created = notify_high_impact_events(db, _settings(), tenant_id="t1")
        assert created >= 1

        notices = db.scalars(select(TenantNotification).where(TenantNotification.tenant_id == "t1")).all()
        kinds = {n.kind for n in notices}
        assert "EVENT_ALERT" in kinds
    finally:
        db.close()


def test_event_alert_respects_cooldown():
    engine, db = _db()
    try:
        _tenant(db, "t1")
        scope = TenantScope(tenant_id="t1")
        ar.create_rule(db, scope, name="Event", alert_type="event",
                       condition={"event_type": "economic_event"}, cooldown_minutes=60)

        pref = IntelligenceUserPreference(tenant_id="t1", notify_events=True, min_importance="high")
        db.add(pref)
        db.commit()

        from datetime import datetime, UTC
        ev = EconomicEvent(provider="manual", external_id="cpi-2", title="CPI Release", currency="USD", importance="high",
                           scheduled_at=datetime.now(UTC))
        db.add(ev)
        db.commit()

        notify_high_impact_events(db, _settings(), tenant_id="t1")
        # Second call should not create another EVENT_ALERT due to cooldown.
        before = db.scalars(select(TenantNotification).where(
            TenantNotification.tenant_id == "t1",
            TenantNotification.kind == "EVENT_ALERT")).all()
        notify_high_impact_events(db, _settings(), tenant_id="t1")
        after = db.scalars(select(TenantNotification).where(
            TenantNotification.tenant_id == "t1",
            TenantNotification.kind == "EVENT_ALERT")).all()
        assert len(after) == len(before)
    finally:
        db.close()
