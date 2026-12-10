from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.strategy.types import is_strategy_signal
from app.models import StrategyTradeAttribution, Trade


class StrategyAttributionService:
    def record_entry(
        self,
        db: Session,
        *,
        trade: Trade,
        strategy_details: list[dict[str, Any]],
        regime: str,
        timeframe: str,
        probabilities: dict[str, float],
    ) -> None:
        contributors = [
            item
            for item in strategy_details
            if str(item.get("action", "")).upper() == "BUY"
            and is_strategy_signal(str(item.get("name", "")))
        ]
        confidence_total = sum(max(0.0, float(item.get("confidence") or 0.0)) for item in contributors)
        if not contributors or confidence_total <= 0:
            return
        for item in contributors:
            strategy_id = str(item["name"])
            confidence = max(0.0, float(item.get("confidence") or 0.0))
            db.add(
                StrategyTradeAttribution(
                    entry_trade_id=trade.id,
                    strategy_id=strategy_id,
                    signal_action="BUY",
                    raw_confidence=confidence,
                    allocation_weight=confidence / confidence_total,
                    calibrated_probability=float(probabilities.get(strategy_id, 0.5)),
                    regime=regime or "unknown",
                    timeframe=timeframe,
                    status="OPEN",
                )
            )
        db.commit()

    def close_open(self, db: Session, *, exit_trade: Trade) -> None:
        rows = db.scalars(
            select(StrategyTradeAttribution)
            .join(Trade, Trade.id == StrategyTradeAttribution.entry_trade_id)
            .where(
                StrategyTradeAttribution.status == "OPEN",
                Trade.execution_symbol == exit_trade.execution_symbol,
            )
            .order_by(StrategyTradeAttribution.entry_trade_id, StrategyTradeAttribution.id)
        ).all()
        if not rows:
            return
        total_weight = sum(max(0.0, row.allocation_weight) for row in rows) or float(len(rows))
        total_pnl = float(exit_trade.realized_pnl or 0.0)
        now = datetime.now(UTC)
        for row in rows:
            weight = max(0.0, row.allocation_weight) / total_weight
            entry = db.get(Trade, row.entry_trade_id)
            attributed_pnl = total_pnl * weight
            capital = float(entry.quote_amount if entry is not None else 0.0)
            row.exit_trade_id = exit_trade.id
            row.status = "CLOSED"
            row.realized_pnl = attributed_pnl
            row.realized_return = attributed_pnl / capital if capital > 0 else 0.0
            row.closed_at = now
            db.add(row)
        db.commit()


class StrategyProbabilityCalibrator:
    """Beta-binomial outcome calibration; neutral until evidence is sufficient."""

    def probabilities(self, db: Session, strategy_ids: list[str], minimum_samples: int = 30) -> dict[str, float]:
        result: dict[str, float] = {}
        for strategy_id in strategy_ids:
            if not is_strategy_signal(strategy_id):
                continue
            outcomes = db.scalars(
                select(StrategyTradeAttribution.realized_pnl).where(
                    StrategyTradeAttribution.strategy_id == strategy_id,
                    StrategyTradeAttribution.status == "CLOSED",
                    StrategyTradeAttribution.realized_pnl.is_not(None),
                )
            ).all()
            if len(outcomes) < minimum_samples:
                result[strategy_id] = 0.5
                continue
            wins = sum(1 for value in outcomes if float(value or 0.0) > 0)
            # Jeffreys prior avoids unstable 0/1 probabilities.
            result[strategy_id] = (wins + 0.5) / (len(outcomes) + 1.0)
        return result

    def is_calibrated(self, db: Session, strategy_ids: list[str], minimum_samples: int = 30) -> bool:
        checked = [strategy_id for strategy_id in strategy_ids if is_strategy_signal(str(strategy_id))]
        if not checked:
            return False
        for strategy_id in checked:
            sample_size = len(
                db.scalars(
                    select(StrategyTradeAttribution.id).where(
                        StrategyTradeAttribution.strategy_id == strategy_id,
                        StrategyTradeAttribution.status == "CLOSED",
                        StrategyTradeAttribution.realized_pnl.is_not(None),
                    )
                ).all()
            )
            if sample_size < minimum_samples:
                return False
        return True

    @staticmethod
    def aggregate(probabilities: dict[str, float], weights: dict[str, float]) -> float:
        selected = [(name, max(0.0, float(weight))) for name, weight in weights.items() if name in probabilities]
        denominator = sum(weight for _, weight in selected)
        if denominator <= 0:
            return 0.5
        return sum(probabilities[name] * weight for name, weight in selected) / denominator
