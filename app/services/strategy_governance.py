from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models import StrategyRegistry, StrategyScorecard, StrategyTradeAttribution
from app.services.performance import calculate_performance
from app.services.portfolio_evaluation import PortfolioContributionEvaluator


class StrategyLifecycle(StrEnum):
    RESEARCH = "RESEARCH"
    BACKTESTING = "BACKTESTING"
    VALIDATION = "VALIDATION"
    PAPER_TRADING = "PAPER_TRADING"
    ACTIVE = "ACTIVE"
    UNDERPERFORMING = "UNDERPERFORMING"
    SUSPENDED = "SUSPENDED"
    RETIRED = "RETIRED"


ALLOWED_TRANSITIONS: dict[StrategyLifecycle, set[StrategyLifecycle]] = {
    StrategyLifecycle.RESEARCH: {StrategyLifecycle.BACKTESTING, StrategyLifecycle.RETIRED},
    StrategyLifecycle.BACKTESTING: {StrategyLifecycle.VALIDATION, StrategyLifecycle.RESEARCH, StrategyLifecycle.RETIRED},
    StrategyLifecycle.VALIDATION: {StrategyLifecycle.PAPER_TRADING, StrategyLifecycle.BACKTESTING, StrategyLifecycle.RETIRED},
    StrategyLifecycle.PAPER_TRADING: {StrategyLifecycle.ACTIVE, StrategyLifecycle.VALIDATION, StrategyLifecycle.SUSPENDED},
    StrategyLifecycle.ACTIVE: {StrategyLifecycle.UNDERPERFORMING, StrategyLifecycle.SUSPENDED},
    StrategyLifecycle.UNDERPERFORMING: {StrategyLifecycle.ACTIVE, StrategyLifecycle.SUSPENDED},
    StrategyLifecycle.SUSPENDED: {StrategyLifecycle.VALIDATION, StrategyLifecycle.RETIRED},
    StrategyLifecycle.RETIRED: set(),
}


class StrategyGovernanceService:
    def __init__(self, settings: Any | None = None) -> None:
        self.portfolio_evaluator = PortfolioContributionEvaluator()
        self.minimum_samples = max(2, int(getattr(settings, "strategy_governance_min_samples", 30)))
        self.minimum_profit_factor = max(0.0, float(getattr(settings, "strategy_governance_min_profit_factor", 1.05)))
        self.maximum_drawdown_pct = max(0.0, float(getattr(settings, "strategy_governance_max_drawdown_pct", 20.0)))
        self.minimum_marginal_sharpe_delta = float(
            getattr(settings, "strategy_governance_min_marginal_sharpe_delta", 0.0)
        )
        self.maximum_correlation = min(
            1.0, max(0.0, float(getattr(settings, "strategy_governance_max_correlation", 0.85)))
        )
        self.maximum_drawdown_increase_pct = max(
            0.0, float(getattr(settings, "strategy_governance_max_drawdown_increase_pct", 2.0))
        )

    def ensure_registry(self, db: Session, catalog: list[dict[str, Any]]) -> None:
        existing = {item.strategy_id: item for item in db.scalars(select(StrategyRegistry)).all()}
        for item in catalog:
            strategy_id = str(item["name"])
            row = existing.get(strategy_id)
            if row is None:
                db.add(
                    StrategyRegistry(
                        strategy_id=strategy_id,
                        display_name=strategy_id.replace("-", " ").title(),
                        hypothesis=str(item.get("description", "")),
                        supported_timeframes=json.dumps(item.get("supported_timeframes", [])),
                        suitable_regimes=json.dumps(item.get("suitable_regimes", [])),
                        lifecycle_stage=StrategyLifecycle.RESEARCH.value,
                        enabled_for_signals=False,
                        status_reason="Registered automatically; evidence is required before activation.",
                    )
                )
            else:
                row.display_name = strategy_id.replace("-", " ").title()
                row.hypothesis = str(item.get("description", row.hypothesis))
        db.commit()

    def list_strategies(self, db: Session) -> list[dict[str, Any]]:
        rows = db.scalars(select(StrategyRegistry).order_by(StrategyRegistry.strategy_id)).all()
        return [self._serialize_registry(db, row) for row in rows]

    def list_tenant_strategies(self, db: Session, tenant_id: str) -> list[dict[str, Any]]:
        """Return the strategy catalog for one tenant without platform scorecards.

        Registry mandate fields are shared platform metadata. Measured performance
        stays platform-only, so tenants get an insufficient-evidence scorecard that
        counts only their own closed attributed trades with a realized result.
        """
        rows = db.scalars(select(StrategyRegistry).order_by(StrategyRegistry.strategy_id)).all()
        samples = dict(
            db.execute(
                select(StrategyTradeAttribution.strategy_id, func.count())
                .where(
                    StrategyTradeAttribution.tenant_id == tenant_id,
                    StrategyTradeAttribution.status == "CLOSED",
                    StrategyTradeAttribution.realized_pnl.is_not(None),
                )
                .group_by(StrategyTradeAttribution.strategy_id)
            ).all()
        )
        return [
            {
                "strategy_id": row.strategy_id,
                "display_name": row.display_name,
                "hypothesis": row.hypothesis,
                "supported_timeframes": json.loads(row.supported_timeframes or "[]"),
                "suitable_regimes": json.loads(row.suitable_regimes or "[]"),
                "lifecycle_stage": row.lifecycle_stage,
                "enabled_for_signals": row.enabled_for_signals,
                "status_reason": row.status_reason,
                "latest_scorecard": self._insufficient_scorecard(
                    row.strategy_id,
                    int(samples.get(row.strategy_id, 0)),
                    "Platform scorecards are not exposed to tenants. Only this tenant's closed trades are counted.",
                ),
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ]

    def active_strategy_ids(self, db: Session) -> list[str]:
        return list(
            db.scalars(
                select(StrategyRegistry.strategy_id)
                .where(
                    StrategyRegistry.lifecycle_stage == StrategyLifecycle.ACTIVE.value,
                    StrategyRegistry.enabled_for_signals.is_(True),
                )
                .order_by(StrategyRegistry.strategy_id)
            ).all()
        )

    def record_scorecard(
        self,
        db: Session,
        *,
        strategy_id: str,
        evaluation_stage: StrategyLifecycle,
        strategy_returns: list[float],
        portfolio_returns: list[float] | None = None,
        candidate_weight: float = 0.10,
        turnover: float = 0.0,
        transaction_costs: float = 0.0,
        periods_per_year: int = 252,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        strategy = db.get(StrategyRegistry, strategy_id)
        if strategy is None:
            raise ValueError(f"Unknown strategy '{strategy_id}'.")
        if evaluation_stage not in {
            StrategyLifecycle.BACKTESTING,
            StrategyLifecycle.VALIDATION,
            StrategyLifecycle.PAPER_TRADING,
            StrategyLifecycle.ACTIVE,
            StrategyLifecycle.UNDERPERFORMING,
        }:
            raise ValueError("Scorecards must represent a measurable testing or deployment stage.")

        metrics = calculate_performance(strategy_returns, periods_per_year)
        portfolio = None
        if portfolio_returns:
            portfolio = self.portfolio_evaluator.evaluate(
                strategy_returns,
                portfolio_returns,
                candidate_weight=candidate_weight,
                minimum_sharpe_delta=self.minimum_marginal_sharpe_delta,
                maximum_absolute_correlation=self.maximum_correlation,
                maximum_drawdown_increase_pct=self.maximum_drawdown_increase_pct,
                periods_per_year=periods_per_year,
            )

        row = StrategyScorecard(
            strategy_id=strategy_id,
            evaluation_stage=evaluation_stage.value,
            **metrics.to_dict(),
            turnover=float(turnover),
            transaction_costs=float(transaction_costs),
            correlation_to_portfolio=portfolio.correlation_to_portfolio if portfolio else None,
            marginal_sharpe_delta=portfolio.marginal_sharpe_delta if portfolio else None,
            marginal_drawdown_delta_pct=portfolio.marginal_drawdown_delta_pct if portfolio else None,
            improves_portfolio=portfolio.improves_portfolio if portfolio else None,
            metadata_json=json.dumps({"portfolio": portfolio.to_dict() if portfolio else None, **(metadata or {})}, default=str),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._serialize_scorecard(row)

    def transition(
        self,
        db: Session,
        *,
        strategy_id: str,
        target: StrategyLifecycle,
        reason: str,
    ) -> dict[str, Any]:
        row = db.get(StrategyRegistry, strategy_id)
        if row is None:
            raise ValueError(f"Unknown strategy '{strategy_id}'.")
        current = StrategyLifecycle(row.lifecycle_stage)
        if target == current:
            return self._serialize_registry(db, row)
        if target not in ALLOWED_TRANSITIONS[current]:
            raise ValueError(f"Invalid lifecycle transition: {current.value} -> {target.value}.")
        if target == StrategyLifecycle.ACTIVE:
            self._validate_activation(db, strategy_id)

        row.lifecycle_stage = target.value
        row.enabled_for_signals = target == StrategyLifecycle.ACTIVE
        row.status_reason = reason.strip() or f"Transitioned from {current.value} to {target.value}."
        row.updated_at = datetime.now(UTC)
        db.commit()
        db.refresh(row)
        return self._serialize_registry(db, row)

    def _validate_activation(self, db: Session, strategy_id: str) -> None:
        required = {StrategyLifecycle.VALIDATION.value, StrategyLifecycle.PAPER_TRADING.value}
        scorecards = db.scalars(
            select(StrategyScorecard)
            .where(StrategyScorecard.strategy_id == strategy_id, StrategyScorecard.evaluation_stage.in_(required))
            .order_by(desc(StrategyScorecard.evaluated_at))
        ).all()
        latest_by_stage: dict[str, StrategyScorecard] = {}
        for scorecard in scorecards:
            latest_by_stage.setdefault(scorecard.evaluation_stage, scorecard)
        missing = required - set(latest_by_stage)
        if missing:
            raise ValueError(f"Activation requires scorecards for: {', '.join(sorted(missing))}.")
        for stage, scorecard in latest_by_stage.items():
            if scorecard.sample_size < self.minimum_samples:
                raise ValueError(f"{stage} scorecard requires at least {self.minimum_samples} observations.")
            if scorecard.expectancy <= 0 or scorecard.profit_factor < self.minimum_profit_factor:
                raise ValueError(f"{stage} scorecard does not demonstrate positive after-cost expectancy.")
            if scorecard.max_drawdown_pct > self.maximum_drawdown_pct:
                raise ValueError(
                    f"{stage} scorecard drawdown {scorecard.max_drawdown_pct:.2f}% exceeds "
                    f"the {self.maximum_drawdown_pct:.2f}% activation limit."
                )
            if scorecard.improves_portfolio is not True:
                raise ValueError(f"{stage} scorecard has not demonstrated positive marginal portfolio contribution.")

    @staticmethod
    def _insufficient_scorecard(strategy_id: str, sample_size: int, message: str) -> dict[str, Any]:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "strategy_id": strategy_id,
            "sample_size": sample_size,
            "message": message,
        }

    def _serialize_registry(self, db: Session, row: StrategyRegistry) -> dict[str, Any]:
        latest = db.scalar(
            select(StrategyScorecard)
            .where(StrategyScorecard.strategy_id == row.strategy_id)
            .order_by(desc(StrategyScorecard.evaluated_at), desc(StrategyScorecard.id))
            .limit(1)
        )
        scorecard = (
            self._serialize_scorecard(latest)
            if latest
            else self._insufficient_scorecard(
                row.strategy_id,
                0,
                "No measured backtest, validation, paper, or live returns have been submitted.",
            )
        )
        return {
            "strategy_id": row.strategy_id,
            "display_name": row.display_name,
            "hypothesis": row.hypothesis,
            "supported_timeframes": json.loads(row.supported_timeframes or "[]"),
            "suitable_regimes": json.loads(row.suitable_regimes or "[]"),
            "lifecycle_stage": row.lifecycle_stage,
            "enabled_for_signals": row.enabled_for_signals,
            "status_reason": row.status_reason,
            "latest_scorecard": scorecard,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def _serialize_scorecard(self, row: StrategyScorecard) -> dict[str, Any]:
        return {
            "id": row.id,
            "strategy_id": row.strategy_id,
            "evaluation_stage": row.evaluation_stage,
            "sample_size": row.sample_size,
            "total_return_pct": row.total_return_pct,
            "expectancy": row.expectancy,
            "sharpe_ratio": row.sharpe_ratio,
            "sortino_ratio": row.sortino_ratio,
            "profit_factor": row.profit_factor,
            "win_rate_pct": row.win_rate_pct,
            "average_win": row.average_win,
            "average_loss": row.average_loss,
            "max_drawdown_pct": row.max_drawdown_pct,
            "maximum_consecutive_losses": row.maximum_consecutive_losses,
            "turnover": row.turnover,
            "transaction_costs": row.transaction_costs,
            "correlation_to_portfolio": row.correlation_to_portfolio,
            "marginal_sharpe_delta": row.marginal_sharpe_delta,
            "marginal_drawdown_delta_pct": row.marginal_drawdown_delta_pct,
            "improves_portfolio": row.improves_portfolio,
            "metadata": json.loads(row.metadata_json or "{}"),
            "evaluated_at": row.evaluated_at.isoformat() if row.evaluated_at else None,
        }
