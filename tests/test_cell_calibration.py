"""Measured hit rates per strategy, timeframe and regime replace mean confidence."""

from __future__ import annotations

import random

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.version import STRATEGY_SET_VERSION
from app.models import Base, StrategyTradeAttribution, Trade
from app.services.strategy_attribution import StrategyProbabilityCalibrator


def build_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def add_closed_rows(
    db: Session,
    strategy_id: str,
    *,
    count: int,
    wins: int,
    timeframe: str = "1h",
    regime: str = "trend",
    version: str = STRATEGY_SET_VERSION,
) -> None:
    for index in range(count):
        entry = Trade(
            symbol="EURUSD",
            signal_symbol="EURUSD",
            execution_symbol="EURUSD",
            side="BUY",
            quantity=1,
            price=100,
            quote_amount=100,
            rsi_value=50,
            signal="BUY",
            status="FILLED",
            is_dry_run=True,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        hit = index < wins
        db.add(
            StrategyTradeAttribution(
                entry_trade_id=entry.id,
                strategy_id=strategy_id,
                signal_action="BUY",
                raw_confidence=0.5,
                allocation_weight=1.0,
                calibrated_probability=0.5,
                regime=regime,
                timeframe=timeframe,
                status="CLOSED",
                hit_target=hit,
                net_positive=hit,
                entry_stop_loss=98.0,
                entry_take_profit=102.0,
                strategy_version=version,
            )
        )
    db.commit()


def test_cell_estimate_reports_value_and_sample_size() -> None:
    db = build_session()
    calibrator = StrategyProbabilityCalibrator()
    add_closed_rows(db, "trend-following", count=30, wins=18)

    estimates = calibrator.cell_estimates(db, timeframe="1h", regime="trend")

    estimate = estimates["trend-following"]
    assert estimate.source == "cell"
    assert estimate.sample_size == 30
    # Jeffreys posterior: (18 + 0.5) / (30 + 1).
    assert estimate.value == round(18.5 / 31.0, 4)
    db.close()


def test_a_cell_below_the_minimum_is_neutral_not_measured() -> None:
    db = build_session()
    calibrator = StrategyProbabilityCalibrator()
    add_closed_rows(db, "momentum", count=29, wins=20)

    estimates = calibrator.cell_estimates(db, timeframe="1h", regime="trend")

    estimate = estimates["momentum"]
    assert estimate.source == "neutral"
    assert estimate.value == 0.5
    assert estimate.sample_size == 29
    assert calibrator.gate_probabilities(estimates, ["momentum"]) is None
    db.close()


def test_rows_from_another_regime_or_version_do_not_count() -> None:
    db = build_session()
    calibrator = StrategyProbabilityCalibrator()
    add_closed_rows(db, "grid", count=40, wins=30, regime="range")
    add_closed_rows(db, "grid", count=40, wins=10, regime="trend", version="2026-01-01.0")

    estimates = calibrator.cell_estimates(
        db, timeframe="1h", regime="trend", strategy_ids=["grid"]
    )

    assert estimates["grid"].sample_size == 0
    assert estimates["grid"].source == "neutral"
    other_cell = calibrator.cell_estimates(db, timeframe="1h", regime="range")
    assert other_cell["grid"].sample_size == 40
    assert other_cell["grid"].source == "cell"
    db.close()


def test_the_gate_needs_every_contributor_measured() -> None:
    db = build_session()
    calibrator = StrategyProbabilityCalibrator()
    add_closed_rows(db, "trend-following", count=30, wins=18)
    add_closed_rows(db, "momentum", count=10, wins=6)

    estimates = calibrator.cell_estimates(
        db, timeframe="1h", regime="trend", strategy_ids=["trend-following", "momentum"]
    )

    assert calibrator.gate_probabilities(estimates, ["trend-following"]) == {
        "trend-following": round(18.5 / 31.0, 4)
    }
    assert calibrator.gate_probabilities(estimates, ["trend-following", "momentum"]) is None
    assert calibrator.gate_probabilities(estimates, []) is None
    db.close()


def make_series(seed: int = 5, n: int = 280, drift: float = 0.0020) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, 0.0012)))
    highs = [c * (1 + abs(r.gauss(0, 0.0006))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, 0.0006))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def first_entry(engine: StrategyEngine, data: dict[str, list[float]]) -> dict[str, list[float]]:
    for index in range(60, len(data["closes"])):
        window = {key: values[: index + 1] for key, values in data.items()}
        if engine.evaluate(window, "1m").action == "BUY":
            return window
    raise AssertionError("the strong up-trend must produce an entry")


def test_a_measured_hit_rate_drives_the_expected_value_gate() -> None:
    engine = StrategyEngine(Settings())
    window = first_entry(engine, make_series())
    baseline = engine.evaluate(window, "1m")
    supporters = [signal.name for signal in baseline.all_strategies if signal.action == "BUY"]
    assert supporters

    optimistic = engine.evaluate(window, "1m", p_hit_by_strategy={name: 0.95 for name in supporters})
    pessimistic = engine.evaluate(window, "1m", p_hit_by_strategy={name: 0.01 for name in supporters})

    assert optimistic.action == "BUY"
    assert optimistic.p_hit == 0.95
    assert baseline.ev_bps is not None and optimistic.ev_bps is not None
    assert optimistic.ev_bps > baseline.ev_bps
    assert pessimistic.action == "HOLD"
    assert pessimistic.block_reason is not None and "EV" in pessimistic.block_reason
    assert pessimistic.p_hit == 0.01


def test_a_partial_probability_map_falls_back_to_confidence() -> None:
    engine = StrategyEngine(Settings())
    window = first_entry(engine, make_series())
    baseline = engine.evaluate(window, "1m")
    supporters = [signal.name for signal in baseline.all_strategies if signal.action == "BUY"]

    partial = engine.evaluate(window, "1m", p_hit_by_strategy={supporters[0]: 0.99})

    assert partial.p_hit == baseline.p_hit
    assert partial.action == baseline.action
