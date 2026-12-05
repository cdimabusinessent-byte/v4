from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Base
from app.services.multi_timeframe import MultiTimeframeDecisionEngine
from app.services.portfolio_evaluation import PortfolioContributionEvaluator
from app.services.strategy_engine import StrategyEngine
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle


def _votes(**actions: str) -> list[SimpleNamespace]:
    confidence = {"1d": 0.82, "4h": 0.78, "1h": 0.75, "15m": 0.68, "5m": 0.64, "1m": 0.55}
    return [
        SimpleNamespace(timeframe=timeframe, vote=actions.get(timeframe, "HOLD"), confidence=confidence[timeframe])
        for timeframe in ("1d", "4h", "1h", "15m", "5m", "1m")
    ]


def test_timeframe_hierarchy_does_not_require_unanimous_agreement() -> None:
    engine = MultiTimeframeDecisionEngine()
    decision = engine.evaluate(
        _votes(**{"1d": "BUY", "4h": "BUY", "1h": "BUY", "15m": "HOLD", "5m": "BUY", "1m": "SELL"})
    )

    assert decision.action == "BUY"
    assert decision.bias_action == "BUY"
    assert decision.setup_confirmed is False
    assert decision.execution_confirmed is True
    assert decision.refinement_supports is False


def test_timeframe_hierarchy_blocks_opposing_setup() -> None:
    engine = MultiTimeframeDecisionEngine()
    decision = engine.evaluate(
        _votes(**{"1d": "BUY", "4h": "BUY", "1h": "BUY", "15m": "SELL", "5m": "BUY", "1m": "BUY"})
    )

    assert decision.action == "HOLD"
    assert any("15M" in reason for reason in decision.reasons)


def test_profitable_but_highly_correlated_strategy_fails_portfolio_gate() -> None:
    evaluator = PortfolioContributionEvaluator()
    candidate = [0.012, -0.003, 0.010, -0.002] * 10
    portfolio = [0.010, -0.0025, 0.009, -0.0015] * 10

    result = evaluator.evaluate(candidate, portfolio, candidate_weight=0.20)

    assert result.standalone_sharpe > 0
    assert result.correlation_to_portfolio is not None
    assert result.correlation_to_portfolio > 0.85
    assert result.improves_portfolio is False
    assert any("correlation" in reason.lower() for reason in result.reasons)


def test_strategy_lifecycle_requires_validation_and_paper_portfolio_evidence() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = StrategyGovernanceService()
    strategy_catalog = StrategyEngine(Settings(enabled_strategies="trend-following")).strategy_catalog()

    candidate = [0.010, 0.004, -0.002, 0.007, -0.001] * 8
    portfolio = [-0.003, 0.002, -0.001, 0.001, 0.0005] * 8

    with Session(engine) as db:
        service.ensure_registry(db, strategy_catalog)
        item = next(item for item in service.list_strategies(db) if item["strategy_id"] == "trend-following")
        assert item["lifecycle_stage"] == "RESEARCH"
        assert item["enabled_for_signals"] is False

        service.transition(db, strategy_id="trend-following", target=StrategyLifecycle.BACKTESTING, reason="Research hypothesis documented.")
        service.transition(db, strategy_id="trend-following", target=StrategyLifecycle.VALIDATION, reason="Backtest completed.")
        service.transition(db, strategy_id="trend-following", target=StrategyLifecycle.PAPER_TRADING, reason="Validation approved.")

        with pytest.raises(ValueError, match="scorecards"):
            service.transition(db, strategy_id="trend-following", target=StrategyLifecycle.ACTIVE, reason="Too early.")

        for stage in (StrategyLifecycle.VALIDATION, StrategyLifecycle.PAPER_TRADING):
            scorecard = service.record_scorecard(
                db,
                strategy_id="trend-following",
                evaluation_stage=stage,
                strategy_returns=candidate,
                portfolio_returns=portfolio,
                candidate_weight=0.10,
            )
            assert scorecard["sample_size"] == 40
            assert scorecard["expectancy"] > 0
            assert scorecard["improves_portfolio"] is True

        active = service.transition(
            db,
            strategy_id="trend-following",
            target=StrategyLifecycle.ACTIVE,
            reason="Validation and paper portfolio gates passed.",
        )
        assert active["lifecycle_stage"] == "ACTIVE"
        assert active["enabled_for_signals"] is True


def test_strategy_engine_holds_when_governance_has_no_active_strategy() -> None:
    engine = StrategyEngine(Settings(enabled_strategies="trend-following"))
    engine.apply_governance([])
    closes = [100.0 + index for index in range(80)]
    decision = engine.evaluate(
        {"closes": closes, "highs": [value + 1 for value in closes], "lows": [value - 1 for value in closes], "volumes": [100.0] * 80},
        "1h",
    )
    assert decision.action == "HOLD"
    assert decision.regime == "governance-hold"
