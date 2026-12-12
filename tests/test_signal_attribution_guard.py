"""Engine fallback signals must never enter calibration or the attribution ledger."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.domain.strategy.types import NON_STRATEGY_SIGNAL_NAMES, is_strategy_signal
from app.models import Base
from app.services.strategy_attribution import StrategyAttributionService, StrategyProbabilityCalibrator


def build_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_pseudo_signal_names_are_known() -> None:
    assert {"regime-filter", "governance-hold", "fallback-rsi"} == set(NON_STRATEGY_SIGNAL_NAMES)
    assert is_strategy_signal("trend-following") is True
    assert is_strategy_signal("regime-filter") is False


def test_attribution_ignores_fallback_details() -> None:
    db = build_session()
    service = StrategyAttributionService()

    # No trade object is touched when every detail is a fallback signal.
    service.record_entry(
        db,
        trade=None,
        strategy_details=[
            {"name": "regime-filter", "action": "BUY", "confidence": 0.9},
            {"name": "governance-hold", "action": "BUY", "confidence": 0.8},
        ],
        regime="range",
        timeframe="1h",
        probabilities={},
    )

    assert db.query(__import__("app.models", fromlist=["StrategyTradeAttribution"]).StrategyTradeAttribution).count() == 0
    db.close()


def test_calibrator_skips_fallback_ids() -> None:
    db = build_session()
    calibrator = StrategyProbabilityCalibrator()

    assert calibrator.probabilities(db, ["regime-filter", "governance-hold"]) == {}
    assert calibrator.is_calibrated(db, ["regime-filter"]) is False
    assert calibrator.probabilities(db, ["trend-following"]) == {"trend-following": 0.5}
    db.close()
