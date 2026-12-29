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


def test_signal_flip_exits_only_in_profit() -> None:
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

        # In profit: flip exits.
        action = service.plan(state, 105, signal_flipped=True)
        assert action.action == "EXIT_ALL"
        assert "Signal engine flipped" in action.reason

        # Not in profit: flip does not exit.
        state2 = service.register_entry(db, trade) if False else state
        # fresh state at a loss price
        trade2 = Trade(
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
        db.add(trade2)
        db.commit()
        db.refresh(trade2)
        state_loss = service.register_entry(db, trade2)
        action_loss = service.plan(state_loss, 96, signal_flipped=True)
        assert action_loss.action != "EXIT_ALL" or "Signal engine flipped" not in action_loss.reason


def test_signal_flip_shadow_mode_does_not_exit(caplog) -> None:
    import logging

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(signal_engine_shadow_mode=True)
    service = PositionManagementService(settings)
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
        with caplog.at_level(logging.INFO, logger="signal_engine.shadow"):
            action = service.plan(state, 105, signal_flipped=True)
        assert action.action == "NONE"
        assert "Shadow" in action.reason
        assert any("Shadow flip-exit" in rec.message for rec in caplog.records)


def test_signal_flip_real_mode_exits() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(signal_engine_shadow_mode=False)
    service = PositionManagementService(settings)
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
        action = service.plan(state, 105, signal_flipped=True)
        assert action.action == "EXIT_ALL"
        assert "Signal engine flipped" in action.reason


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
            "use_auto_exit_plan": True,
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


def test_setup_time_stop_is_saved_and_enforced() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = PositionManagementService()
    opened = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    with Session(engine) as db:
        trade = _register_trade(db, created_at=opened)
        state = service.register_entry(
            db,
            trade,
            time_stop_minutes=1200.0,
            time_stop_bars=20,
            time_stop_label="Mean-reversion",
        )
        policy = json.loads(state.policy_json)
        assert policy["time_stop_minutes"] == 1200.0
        assert policy["time_stop_bars"] == 20
        assert policy["time_stop_label"] == "Mean-reversion"

        # 19 bars in: still managed, no exit.
        before = service.plan(state, 100.0, now=opened + timedelta(minutes=19 * 60))
        assert before.action == "NONE"
        # 20 bars in: the setup time stop exits the position.
        after = service.plan(state, 100.0, now=opened + timedelta(minutes=20 * 60))
        assert after.action == "EXIT_ALL"
        assert after.reason == "Mean-reversion time stop reached (20 bars)."

        # An entry without a setup time stop keeps the five global fields only.
        other = _register_trade(db)
        plain = service.register_entry(db, other)
        assert "time_stop_minutes" not in json.loads(plain.policy_json)


def test_use_auto_exit_plan_off_skips_automatic_management() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(
        use_auto_exit_plan=False,
        trend_break_exit_enabled=True,
        trailing_mode="atr",
    )
    service = PositionManagementService(settings)
    opened = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    with Session(engine) as db:
        trade = _register_trade(db, created_at=opened)
        state = service.register_entry(db, trade)
        policy = json.loads(state.policy_json)
        assert policy["use_auto_exit_plan"] is False

        # No break-even, partial, trail, max hold, trend break or flip exit.
        late = opened + timedelta(days=3)
        assert service.plan(state, 107.5, now=late, atr=2.0, trend_broken=True, signal_flipped=True).action == "NONE"
        assert service.plan(state, 110, now=late, atr=2.0, trend_broken=True, signal_flipped=True).action == "NONE"
        assert service.plan(state, 112, now=late, atr=2.0, trend_broken=True, signal_flipped=True).action == "NONE"

        # The hard stop loss still protects the position.
        stopped = service.plan(state, 94, now=late)
        assert stopped.action == "EXIT_ALL"
        assert stopped.reason == "Stop invalidation."

        # An old saved policy without the switch keeps the automatic plan on.
        legacy_trade = _register_trade(db)
        legacy = service.register_entry(db, legacy_trade)
        legacy_policy = json.loads(legacy.policy_json)
        legacy_policy.pop("use_auto_exit_plan")
        legacy.policy_json = json.dumps(legacy_policy)
        db.add(legacy)
        db.commit()
        assert service.plan(legacy, 107.5).action == "AMEND_STOP"


def test_exit_policy_rejects_invalid_settings() -> None:
    assert PositionManagementService().exit_policy() == {
        "use_auto_exit_plan": True,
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


def test_position_management_short_side_break_even_partial_trailing() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = PositionManagementService()
    with Session(engine) as db:
        trade = Trade(
            symbol="EURUSD",
            execution_symbol="EURUSD",
            side="SELL",
            quantity=1,
            price=100,
            quote_amount=100,
            rsi_value=50,
            signal="SELL",
            status="FILLED",
            entry_stop_loss=105,
            entry_take_profit=85,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        state = service.register_entry(db, trade)
        assert state.initial_stop == 105

        # 1R profit for a short: (100 - 95) / 5 = 1R -> break-even, stop to entry.
        break_even = service.plan(state, 95)
        assert break_even.action == "AMEND_STOP" and break_even.new_stop == 100
        state = service.apply(db, break_even, 95, tenant_id="local")

        # 2R profit: partial exit and trail.
        partial = service.plan(state, 90)
        assert partial.action == "PARTIAL_AND_AMEND" and partial.exit_quantity == 0.5
        state = service.apply(db, partial, 90, tenant_id="local")
        assert state.stage == "PARTIAL_PROFIT" and state.remaining_quantity == 0.5

        # Trail moves down as price falls.
        trail = service.plan(state, 88)
        assert trail.action == "AMEND_STOP"
        assert trail.new_stop < 100


def test_position_management_short_stop_hit() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = PositionManagementService()
    with Session(engine) as db:
        trade = Trade(
            symbol="EURUSD",
            execution_symbol="EURUSD",
            side="SELL",
            quantity=1,
            price=100,
            quote_amount=100,
            rsi_value=50,
            signal="SELL",
            status="FILLED",
            entry_stop_loss=105,
            entry_take_profit=85,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        state = service.register_entry(db, trade)
        action = service.plan(state, 106)
        assert action.action == "EXIT_ALL" and "Stop" in action.reason


def test_trend_break_exit_enabled() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(trend_break_exit_enabled=True)
    service = PositionManagementService(settings)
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
        action = service.plan(state, 101, trend_broken=True)
        assert action.action == "EXIT_ALL" and "Trend break" in action.reason


def test_atr_trailing_mode() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    settings = Settings(trailing_mode="atr", trailing_distance_r=1.0)
    service = PositionManagementService(settings)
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
        # break-even first
        be = service.plan(state, 105, atr=2.0)
        assert be.action == "AMEND_STOP"
        state = service.apply(db, be, 105, tenant_id="local")
        partial = service.plan(state, 110, atr=2.0)
        assert partial.action == "PARTIAL_AND_AMEND"
        # trail uses atr * trailing_distance_r = 2.0
        assert partial.new_stop == pytest.approx(110 - 2.0)
