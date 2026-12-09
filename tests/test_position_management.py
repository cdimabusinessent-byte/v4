from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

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
