from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.strategy.types import is_strategy_signal
from app.domain.strategy.version import STRATEGY_SET_VERSION
from app.models import StrategyTradeAttribution, Trade


def outcome_labels(
    signal_action: str,
    exit_price: float | None,
    take_profit: float | None,
    realized_pnl: float | None,
) -> tuple[bool | None, bool | None]:
    """Return ``(hit_target, net_positive)`` for one closed row.

    ``hit_target`` answers the EV-gate question: did the exit price reach the
    take profit that was planned at entry. It is None when the level or the exit
    price is unknown. ``net_positive`` answers the scorecard question: did the
    row finish above zero after costs.

    The exit fill is the only evidence used. A stop that is hit inside the bar
    and recovered shows as a miss only if the position actually exits there.
    """
    hit_target: bool | None = None
    if exit_price is not None and take_profit is not None and float(exit_price) > 0:
        price = float(exit_price)
        level = float(take_profit)
        hit_target = price >= level if signal_action == "BUY" else price <= level
    net_positive = None if realized_pnl is None else float(realized_pnl) > 0
    return hit_target, net_positive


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
        strategy_version: str | None = None,
    ) -> None:
        """Record one row per directional contributor on the trade's side.

        A BUY trade records its BUY supporters and a SELL trade records its SELL
        supporters. Recording only BUY rows made every short invisible to
        calibration.
        """
        if trade is None:
            return
        side = str(trade.side or "").upper()
        if side not in {"BUY", "SELL"}:
            return
        contributors = [
            item
            for item in strategy_details
            if str(item.get("action", "")).upper() == side
            and is_strategy_signal(str(item.get("name", "")))
        ]
        confidence_total = sum(max(0.0, float(item.get("confidence") or 0.0)) for item in contributors)
        if not contributors or confidence_total <= 0:
            return
        version = strategy_version or STRATEGY_SET_VERSION
        for item in contributors:
            strategy_id = str(item["name"])
            confidence = max(0.0, float(item.get("confidence") or 0.0))
            db.add(
                StrategyTradeAttribution(
                    entry_trade_id=trade.id,
                    strategy_id=strategy_id,
                    signal_action=side,
                    raw_confidence=confidence,
                    allocation_weight=confidence / confidence_total,
                    calibrated_probability=float(probabilities.get(strategy_id, 0.5)),
                    regime=regime or "unknown",
                    timeframe=timeframe,
                    status="OPEN",
                    entry_stop_loss=trade.entry_stop_loss,
                    entry_take_profit=trade.entry_take_profit,
                    strategy_version=version,
                )
            )
        db.commit()

    def close_open(self, db: Session, *, exit_trade: Trade, entry_trade_id: int | None = None) -> None:
        """Close the rows of the entry that just exited, and label them.

        The earlier version closed every open row for the symbol. A partial exit
        on one position therefore closed the rows of a later, still-open entry.
        Without an explicit ``entry_trade_id`` the oldest open entry for the
        symbol is used, which matches one position per symbol.
        """
        symbol = exit_trade.execution_symbol or exit_trade.symbol
        rows = db.scalars(
            select(StrategyTradeAttribution)
            .join(Trade, Trade.id == StrategyTradeAttribution.entry_trade_id)
            .where(
                StrategyTradeAttribution.status == "OPEN",
                Trade.execution_symbol == symbol,
            )
            .order_by(StrategyTradeAttribution.entry_trade_id, StrategyTradeAttribution.id)
        ).all()
        if not rows:
            return
        target_entry_id = entry_trade_id if entry_trade_id is not None else min(
            row.entry_trade_id for row in rows
        )
        rows = [row for row in rows if row.entry_trade_id == target_entry_id]
        if not rows:
            return
        total_weight = sum(max(0.0, row.allocation_weight) for row in rows) or float(len(rows))
        total_pnl = float(exit_trade.realized_pnl or 0.0)
        exit_price = exit_trade.fill_price or exit_trade.price
        now = datetime.now(UTC)
        for row in rows:
            weight = max(0.0, row.allocation_weight) / total_weight
            entry = db.get(Trade, row.entry_trade_id)
            attributed_pnl = total_pnl * weight
            capital = float(entry.quote_amount if entry is not None else 0.0)
            take_profit = row.entry_take_profit
            if take_profit is None and entry is not None:
                take_profit = entry.entry_take_profit
            row.exit_trade_id = exit_trade.id
            row.status = "CLOSED"
            row.realized_pnl = attributed_pnl
            row.realized_return = attributed_pnl / capital if capital > 0 else 0.0
            row.hit_target, row.net_positive = outcome_labels(
                row.signal_action,
                float(exit_price) if exit_price is not None else None,
                float(take_profit) if take_profit is not None else None,
                attributed_pnl,
            )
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
