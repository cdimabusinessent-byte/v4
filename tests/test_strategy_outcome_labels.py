"""Outcome labels for calibration: TP-before-SL, net PnL, version and side."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.domain.strategy.version import STRATEGY_SET_VERSION
from app.models import Base, StrategyTradeAttribution, Trade
from app.services.position_management import PositionManagementService
from app.services.strategy_attribution import (
    StrategyAttributionService,
    bar_path_hit,
    management_hit,
    outcome_labels,
)


def build_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def trade(
    side: str,
    *,
    pnl: float | None = None,
    fill_price: float | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
) -> Trade:
    return Trade(
        symbol="EURUSD",
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        side=side,
        quantity=1,
        price=100,
        quote_amount=100,
        rsi_value=50,
        signal=side,
        status="FILLED",
        fill_price=fill_price,
        realized_pnl=pnl,
        entry_stop_loss=stop_loss,
        entry_take_profit=take_profit,
        is_dry_run=True,
    )


def test_sell_entry_records_sell_contributors_only() -> None:
    db = build_session()
    service = StrategyAttributionService()
    entry = trade("SELL", stop_loss=102.0, take_profit=98.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)

    service.record_entry(
        db,
        trade=entry,
        strategy_details=[
            {"name": "mean-reversion", "action": "SELL", "confidence": 0.6},
            {"name": "grid", "action": "SELL", "confidence": 0.2},
            {"name": "trend-following", "action": "BUY", "confidence": 0.9},
        ],
        regime="range",
        timeframe="1h",
        probabilities={},
    )

    rows = db.query(StrategyTradeAttribution).order_by(StrategyTradeAttribution.strategy_id).all()
    assert [row.strategy_id for row in rows] == ["grid", "mean-reversion"]
    assert all(row.signal_action == "SELL" for row in rows)
    assert all(row.entry_take_profit == 98.0 for row in rows)
    assert all(row.entry_stop_loss == 102.0 for row in rows)
    assert all(row.strategy_version == STRATEGY_SET_VERSION for row in rows)
    assert round(sum(row.allocation_weight for row in rows), 8) == 1.0
    db.close()


def test_target_hit_is_labelled_separately_from_net_pnl() -> None:
    db = build_session()
    service = StrategyAttributionService()
    entry = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    service.record_entry(
        db,
        trade=entry,
        strategy_details=[{"name": "breakout", "action": "BUY", "confidence": 0.7}],
        regime="breakout",
        timeframe="1h",
        probabilities={},
    )

    exit_trade = trade("SELL", pnl=25.0, fill_price=102.4)
    db.add(exit_trade)
    db.commit()
    db.refresh(exit_trade)
    service.close_open(db, exit_trade=exit_trade, entry_trade_id=entry.id)

    row = db.query(StrategyTradeAttribution).one()
    assert row.status == "CLOSED"
    assert row.hit_target is True
    assert row.net_positive is True
    assert row.exit_trade_id == exit_trade.id
    db.close()


def test_stop_exit_is_a_miss_even_when_the_rule_says_hit() -> None:
    db = build_session()
    service = StrategyAttributionService()
    entry = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    service.record_entry(
        db,
        trade=entry,
        strategy_details=[{"name": "momentum", "action": "BUY", "confidence": 0.7}],
        regime="trend",
        timeframe="1m",
        probabilities={},
    )

    exit_trade = trade("SELL", pnl=-12.0, fill_price=97.9)
    db.add(exit_trade)
    db.commit()
    db.refresh(exit_trade)
    service.close_open(db, exit_trade=exit_trade)

    row = db.query(StrategyTradeAttribution).one()
    assert row.hit_target is False
    assert row.net_positive is False
    db.close()


def test_closing_one_entry_leaves_a_later_entry_open() -> None:
    db = build_session()
    service = StrategyAttributionService()
    first = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(first)
    db.commit()
    db.refresh(first)
    second = trade("BUY", stop_loss=99.0, take_profit=104.0)
    db.add(second)
    db.commit()
    db.refresh(second)
    for entry, name in ((first, "trend-following"), (second, "scalping")):
        service.record_entry(
            db,
            trade=entry,
            strategy_details=[{"name": name, "action": "BUY", "confidence": 0.6}],
            regime="trend",
            timeframe="1h",
            probabilities={},
        )

    exit_trade = trade("SELL", pnl=20.0, fill_price=102.1)
    db.add(exit_trade)
    db.commit()
    db.refresh(exit_trade)
    service.close_open(db, exit_trade=exit_trade)

    rows = {
        row.strategy_id: row
        for row in db.query(StrategyTradeAttribution).order_by(StrategyTradeAttribution.id).all()
    }
    assert rows["trend-following"].status == "CLOSED"
    assert rows["trend-following"].hit_target is True
    assert rows["scalping"].status == "OPEN"
    assert rows["scalping"].realized_pnl is None
    db.close()


def test_labels_are_none_without_a_level_or_an_exit() -> None:
    assert outcome_labels("BUY", 101.0, None, None) == (None, None)
    assert outcome_labels("BUY", None, 102.0, 5.0) == (None, True)
    assert outcome_labels("SELL", 97.5, 98.0, -3.0) == (True, False)


def test_a_bar_that_touches_the_stop_first_is_a_miss() -> None:
    """The exit fill is at the target, but the stop was touched on the way."""
    db = build_session()
    service = StrategyAttributionService()
    entry = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    service.record_entry(
        db,
        trade=entry,
        strategy_details=[{"name": "trend-following", "action": "BUY", "confidence": 0.7}],
        regime="trend",
        timeframe="1h",
        probabilities={},
    )

    exit_trade = trade("SELL", pnl=25.0, fill_price=102.4)
    db.add(exit_trade)
    db.commit()
    db.refresh(exit_trade)
    service.close_open(
        db,
        exit_trade=exit_trade,
        entry_trade_id=entry.id,
        bars=[(100.5, 99.4), (100.2, 97.9), (102.5, 101.0)],
    )

    row = db.query(StrategyTradeAttribution).one()
    assert row.hit_target is False
    assert row.net_positive is True
    db.close()


def test_a_bar_that_touches_both_levels_counts_as_a_stop() -> None:
    assert bar_path_hit("BUY", [(102.5, 97.5)], 98.0, 102.0) is False
    assert bar_path_hit("BUY", [(101.0, 98.5), (102.5, 101.0)], 98.0, 102.0) is True
    assert bar_path_hit("SELL", [(102.5, 97.5)], 102.0, 98.0) is False
    assert bar_path_hit("BUY", [(101.0, 99.0)], 98.0, 102.0) is None


def test_the_management_state_decides_when_no_bars_are_given() -> None:
    db = build_session()
    service = StrategyAttributionService()
    management = PositionManagementService()
    entry = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    state = management.register_entry(db, entry)
    service.record_entry(
        db,
        trade=entry,
        strategy_details=[{"name": "momentum", "action": "BUY", "confidence": 0.7}],
        regime="trend",
        timeframe="1h",
        probabilities={},
    )
    # The target was seen first, then the stop, then the position exited at the stop.
    state.target_reached_at = datetime.now(UTC) - timedelta(minutes=5)
    state.stop_reached_at = datetime.now(UTC)
    db.add(state)
    db.commit()

    exit_trade = trade("SELL", pnl=-10.0, fill_price=97.9)
    db.add(exit_trade)
    db.commit()
    db.refresh(exit_trade)
    service.close_open(db, exit_trade=exit_trade, entry_trade_id=entry.id)

    row = db.query(StrategyTradeAttribution).one()
    assert row.hit_target is True
    assert row.net_positive is False
    db.close()


def test_observe_records_the_first_observation_of_each_level() -> None:
    db = build_session()
    management = PositionManagementService()
    entry = trade("BUY", stop_loss=98.0, take_profit=102.0)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    state = management.register_entry(db, entry)

    management.observe(db, state, 101.0, entry.tenant_id)
    assert state.target_reached_at is None and state.stop_reached_at is None
    management.observe(db, state, 102.1, entry.tenant_id)
    first_target = state.target_reached_at
    management.observe(db, state, 103.0, entry.tenant_id)
    assert state.target_reached_at == first_target
    management.observe(db, state, 97.9, entry.tenant_id)

    assert state.lowest_price == 97.9
    assert state.highest_price == 103.0
    assert management_hit(state) is True
    db.close()
