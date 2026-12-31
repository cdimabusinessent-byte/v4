"""Focused tests for the manual BUY ticket gate and opt-in."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models import Base, ExternalSignalTicket, TenantRuntimeState
from app.services.manual_signals import manual_buy_gate_errors
from app.services.tenancy import TenantScope


def _db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _ticket(**overrides):
    values = dict(
        id=1,
        tenant_id="t1",
        symbol="EURUSD",
        side="BUY",
        order_type="MARKET",
        reference_price=1.0850,
        stop_loss=1.0810,
        take_profit=1.0930,
        risk_pct=0.5,
        lot_size=0.12,
        risk_amount=48.0,
        status="DRAFT",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    values.update(overrides)
    return ExternalSignalTicket(**values)


def _settings(**overrides):
    settings = Settings()
    settings.manual_signal_execution_enabled = True
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def test_gate_blocks_when_flag_is_off() -> None:
    db = _db()
    scope = TenantScope(tenant_id="t1")
    db.add(TenantRuntimeState(tenant_id="t1", manual_signal_enabled=True))
    db.commit()
    errors = manual_buy_gate_errors(db, _settings(manual_signal_execution_enabled=False), scope, _ticket(), 1.0850)
    assert "Manual signal execution is disabled." in errors


def test_gate_blocks_without_tenant_opt_in() -> None:
    db = _db()
    scope = TenantScope(tenant_id="t1")
    errors = manual_buy_gate_errors(db, _settings(), scope, _ticket(), 1.0850)
    assert any("opt in" in item for item in errors)


def test_gate_passes_with_flag_opt_in_and_clean_state() -> None:
    db = _db()
    scope = TenantScope(tenant_id="t1")
    db.add(TenantRuntimeState(tenant_id="t1", manual_signal_enabled=True))
    db.commit()
    errors = manual_buy_gate_errors(db, _settings(), scope, _ticket(), 1.0850)
    assert errors == []


def test_gate_blocks_expired_stale_and_bad_price_tickets() -> None:
    db = _db()
    scope = TenantScope(tenant_id="t1")
    db.add(TenantRuntimeState(tenant_id="t1", manual_signal_enabled=True))
    db.commit()
    expired = _ticket(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    assert any("expired" in item for item in manual_buy_gate_errors(db, _settings(), scope, expired, 1.0850))
    stale = _ticket()
    assert any("Price moved" in item for item in manual_buy_gate_errors(db, _settings(), scope, stale, 1.1000))
    assert any("take profit" in item for item in manual_buy_gate_errors(db, _settings(), scope, _ticket(), 1.0950))
