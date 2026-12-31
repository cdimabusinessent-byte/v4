"""Focused tests for the server-side what-if stress test."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models import Base, PositionManagementState, Trade
from app.services.risk_stress import build_stress_test


def _db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _add_position(db: Session, *, tenant_id="t1", symbol="EURUSD", side="BUY", quantity=10000, price=1.1):
    trade = Trade(
        tenant_id=tenant_id,
        symbol=symbol,
        side=side,
        quantity=quantity,
        price=price,
        quote_amount=quantity * price,
        rsi_value=0,
        signal=side,
        status="OPEN",
    )
    db.add(trade)
    db.flush()
    db.add(
        PositionManagementState(
            tenant_id=tenant_id,
            entry_trade_id=trade.id,
            execution_symbol=symbol,
            stage="OPEN_RUNNER",
            entry_price=price,
            initial_stop=price - 0.01,
            current_stop=price - 0.01,
            take_profit=price + 0.02,
            initial_quantity=quantity,
            remaining_quantity=quantity,
            highest_price=price,
            policy_json="{}",
            opened_at=datetime.now(UTC),
        )
    )
    db.commit()


def test_stress_test_long_position_loses_when_market_falls() -> None:
    db = _db()
    _add_position(db)
    result = build_stress_test(db, "t1", move_pct=-1.0, symbol="EURUSD")
    assert result["gross_notional"] == 11000.0
    assert result["signed_notional"] == 11000.0
    assert result["estimated_impact"] == -110.0
    assert "EURUSD" in result["message"]
    assert "-110.00" in result["message"]
    assert result["items"][0]["symbol"] == "EURUSD"
    assert result["positions"] == 1


def test_stress_test_short_position_gains_when_market_falls() -> None:
    db = _db()
    _add_position(db, side="SELL")
    result = build_stress_test(db, "t1", move_pct=-1.0)
    assert result["signed_notional"] == -11000.0
    assert result["estimated_impact"] == 110.0


def test_stress_test_is_tenant_isolated_and_validates_move() -> None:
    db = _db()
    _add_position(db, tenant_id="other")
    empty = build_stress_test(db, "t1", move_pct=-1.0)
    assert empty["gross_notional"] == 0.0
    assert empty["estimated_impact"] == 0.0
    assert "No open exposure" in empty["message"]
    try:
        build_stress_test(db, "t1", move_pct=99)
    except ValueError as exc:
        assert "between" in str(exc)
    else:
        raise AssertionError("out-of-range move must fail")
