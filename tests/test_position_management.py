from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import json

import pytest

from app.config import Settings
from app.models import Base, Trade
from app.services.position_management import PositionManagementService


def test_position_management_break_even_partial_trailing_and_close() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = PositionManagementService()
    with Session(engine) as db:
        trade = Trade(
            symbol="EURUSD",
            execution_symbol="EURUSD",
            side="BUY",
            quantity=1,
            price=100,
            quote_amount=100,
            rsi_value=50,
            signal="BUY",
            status="FILLED",
            entry_stop_loss=95,
            entry_take_profit=115,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        state = service.register_entry(db, trade)

        break_even = service.plan(state, 105)
        assert break_even.action == "AMEND_STOP" and break_even.new_stop == 100
        state = service.apply(db, break_even, 105, tenant_id="local")
        partial = service.plan(state, 110)
        assert partial.action == "PARTIAL_AND_AMEND" and partial.exit_quantity == 0.5
        state = service.apply(db, partial, 110, tenant_id="local")
        assert state.stage == "PARTIAL_PROFIT" and state.remaining_quantity == 0.5
        trail = service.plan(state, 112)
        assert trail.action == "AMEND_STOP" and trail.new_stop == 107
        service.close_symbol(db, "EURUSD", "local")
        db.refresh(state)
        assert state.stage == "CLOSED" and state.remaining_quantity == 0


def _register_trade(db, *, created_at=None, status="FILLED") -> Trade:
    trade = Trade(
        symbol="EURUSD",
        execution_symbol="EURUSD",
        side="BUY",
        quantity=1,
        price=100,
        quote_amount=100,
        rsi_value=50,
        signal="BUY",
        status=status,
        entry_stop_loss=95,
        entry_take_profit=115,
        is_dry_run=True,
        created_at=created_at or datetime.now(UTC),
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


def test_settings_exit_plan_is_saved_when_a_position_opens() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(
        break_even_r=1.5,
        partial_target_r=3.0,
        partial_fraction=0.25,
        trailing_distance_r=0.75,
        maximum_holding_minutes=240,
    )
    service = PositionManagementService(settings)
    with Session(engine) as db:
        trade = _register_trade(db)
        state = service.register_entry(db, trade)
        policy = json.loads(state.policy_json)
        assert policy == {
            "break_even_r": 1.5,
            "partial_target_r": 3.0,
            "partial_fraction": 0.25,
            "trailing_distance_r": 0.75,
            "maximum_holding_minutes": 240.0,
        }

        # Break-even triggers at 1.5R (price 107.5) now, not at 1R.
        assert service.plan(state, 106).action == "NONE"
        break_even = service.plan(state, 107.5)
        assert break_even.action == "AMEND_STOP" and break_even.new_stop == 100
        assert "1.5-R" in break_even.reason
        state = service.apply(db, break_even, 107.5, tenant_id="local")

        # Partial takes a quarter of the position at 3R (price 115).
        partial = service.plan(state, 115)
        assert partial.action == "PARTIAL_AND_AMEND"
        assert partial.exit_quantity == pytest.approx(0.25)
        assert "3-R" in partial.reason
        # The new stop trails 0.75R (3.75) behind price.
        assert partial.new_stop == pytest.approx(111.25)
        state = service.apply(db, partial, 115, tenant_id="local")

        # The open position keeps the policy it started with after settings change.
        changed = settings.model_copy(update={"trailing_distance_r": 2.0, "maximum_holding_minutes": 5})
        service.settings = changed
        trail = service.plan(state, 117)
        assert trail.action == "AMEND_STOP"
        assert trail.new_stop == pytest.approx(117 - 5 * 0.75)
        assert trail.reason == "Structure-preserving trail."


def test_exit_policy_rejects_invalid_settings() -> None:
    assert PositionManagementService().exit_policy() == {
        "break_even_r": 1.0,
        "partial_target_r": 2.0,
        "partial_fraction": 0.5,
        "trailing_distance_r": 1.0,
        "maximum_holding_minutes": 1440.0,
    }
    for bad in (
        {"break_even_r": 0.0},
        {"partial_target_r": -1.0},
        {"partial_fraction": 0.0},
        {"partial_fraction": 1.0},
        {"trailing_distance_r": 0.0},
        {"maximum_holding_minutes": 0},
    ):
        with pytest.raises(ValueError):
            PositionManagementService(Settings(**bad)).exit_policy()


def test_position_management_time_exit_and_optimistic_version_guard() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = PositionManagementService()
    with Session(engine) as db:
        trade = Trade(
            symbol="TEST",
            side="BUY",
            quantity=1,
            price=10,
            quote_amount=10,
            rsi_value=50,
            signal="BUY",
            status="FILLED",
            entry_stop_loss=9,
            is_dry_run=True,
            created_at=datetime.now(UTC) - timedelta(days=2),
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        state = service.register_entry(db, trade)
        action = service.plan(state, 10)
        assert action.action == "EXIT_ALL"
        state.version += 1
        db.commit()
        try:
            service.apply(db, action, 10, tenant_id="local")
        except ValueError as exc:
            assert "stale" in str(exc)
        else:
            raise AssertionError("Stale management action was accepted")
