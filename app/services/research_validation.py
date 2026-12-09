from __future__ import annotations

import hashlib
import json
from typing import Any, Union

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ResearchExperiment
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle
from app.services.tenancy import PlatformScope, TenantScope


Scope = Union[TenantScope, PlatformScope]


class ResearchValidationService:
    """Persists immutable simulator evidence and derives lifecycle scorecards."""

    def __init__(self, governance: StrategyGovernanceService) -> None:
        self.governance = governance

    def ingest(
        self,
        db: Session,
        scope: Scope,
        *,
        strategy_id: str,
        stage: StrategyLifecycle,
        backtest_result: dict[str, Any],
        portfolio_returns: list[float] | None = None,
    ) -> dict[str, Any]:
        returns = [float(value) for value in backtest_result.get("oos_trade_returns", [])]
        if len(returns) < 2:
            raise ValueError("Research ingestion requires at least two out-of-sample trade returns.")
        if stage not in {StrategyLifecycle.BACKTESTING, StrategyLifecycle.VALIDATION}:
            raise ValueError("Automated research ingestion supports BACKTESTING or VALIDATION evidence.")

        canonical = json.dumps(backtest_result, sort_keys=True, separators=(",", ":"), default=str)
        artifact_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        dataset_payload = {
            "market_data_symbol": backtest_result.get("market_data_symbol"),
            "interval": backtest_result.get("interval"),
            "candles": backtest_result.get("candles"),
            "start": (backtest_result.get("oos_equity_curve") or [{}])[0].get("timestamp"),
            "end": (backtest_result.get("oos_equity_curve") or [{}])[-1].get("timestamp"),
        }
        dataset_fingerprint = hashlib.sha256(
            json.dumps(dataset_payload, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        existing = db.scalar(
            select(ResearchExperiment).where(
                ResearchExperiment.tenant_id == scope.tenant_id,
                ResearchExperiment.strategy_id == strategy_id,
                ResearchExperiment.artifact_hash == artifact_hash,
            )
        )
        if existing is not None:
            raise ValueError("This immutable research artifact has already been ingested.")

        scorecard = self.governance.record_scorecard(
            db,
            strategy_id=strategy_id,
            evaluation_stage=stage,
            strategy_returns=returns,
            portfolio_returns=portfolio_returns,
            turnover=float(backtest_result.get("completed_trades") or 0.0),
            transaction_costs=float(backtest_result.get("estimated_transaction_costs") or 0.0),
            metadata={
                "dataset_fingerprint": dataset_fingerprint,
                "artifact_hash": artifact_hash,
                "trust_assessment": backtest_result.get("trust_assessment"),
                "bootstrap": backtest_result.get("bootstrap"),
                "parameter_sensitivity": backtest_result.get("parameter_sensitivity"),
            },
        )
        experiment = ResearchExperiment(
            tenant_id=scope.tenant_id,
            strategy_id=strategy_id,
            evaluation_stage=stage.value,
            dataset_fingerprint=dataset_fingerprint,
            artifact_hash=artifact_hash,
            artifact_json=canonical,
            scorecard_id=int(scorecard["id"]),
        )
        db.add(experiment)
        db.commit()
        db.refresh(experiment)
        return {
            "experiment_id": experiment.id,
            "strategy_id": strategy_id,
            "evaluation_stage": stage.value,
            "dataset_fingerprint": dataset_fingerprint,
            "artifact_hash": artifact_hash,
            "scorecard": scorecard,
        }
