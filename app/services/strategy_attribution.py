from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.domain.strategy.types import is_strategy_signal
from app.domain.strategy.version import STRATEGY_SET_VERSION
from app.models import PositionManagementState, StrategyTradeAttribution, Trade


def bar_path_hit(
    signal_action: str,
    bars: list[Any] | None,
    stop_loss: float | None,
    take_profit: float | None,
) -> bool | None:
    """Walk the bars in order and say which level was touched first.

    A bar that touches both levels counts as a stop, because the order inside a
    bar is unknown and the cautious answer is the one that does not inflate the
    hit rate. Returns None when the bars do not touch either level, so the caller
    can use other evidence.
    """
    if not bars or stop_loss is None or take_profit is None:
        return None
    stop = float(stop_loss)
    target = float(take_profit)
    for bar in bars:
        if isinstance(bar, dict):
            high = float(bar["high"])
            low = float(bar["low"])
        else:
            high = float(bar[0])
            low = float(bar[1])
        if signal_action == "BUY":
            if low <= stop:
                return False
            if high >= target:
                return True
        else:
            if high >= stop:
                return False
            if low <= target:
                return True
    return None


def management_hit(management: Any | None) -> bool | None:
    """Say which level the management state observed first.

    The state records the first cycle that saw each level. When both were seen,
    the earlier timestamp wins. When only one was seen, that one decides.
    """
    if management is None:
        return None
    target_at = getattr(management, "target_reached_at", None)
    stop_at = getattr(management, "stop_reached_at", None)
    if target_at is not None and stop_at is not None:
        return target_at <= stop_at
    if target_at is not None:
        return True
    if stop_at is not None:
        return False
    return None


def outcome_labels(
    signal_action: str,
    exit_price: float | None,
    take_profit: float | None,
    realized_pnl: float | None,
    *,
    stop_loss: float | None = None,
    bars: list[Any] | None = None,
    management: Any | None = None,
) -> tuple[bool | None, bool | None]:
    """Return ``(hit_target, net_positive)`` for one closed row.

    ``hit_target`` answers the EV-gate question: did the trade reach the planned
    take profit before its stop. Evidence is used in this order:

    1. the bar path, when the caller has the bars of the position's life;
    2. the management state, which records the first observation of each level;
    3. the exit fill, which cannot see a stop that was touched and recovered.

    ``net_positive`` answers the scorecard question: did the row finish above
    zero after costs.
    """
    hit_target = bar_path_hit(signal_action, bars, stop_loss, take_profit)
    if hit_target is None:
        hit_target = management_hit(management)
    if hit_target is None and exit_price is not None and take_profit is not None and float(exit_price) > 0:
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

    def close_open(
        self,
        db: Session,
        *,
        exit_trade: Trade,
        entry_trade_id: int | None = None,
        bars: list[Any] | None = None,
    ) -> None:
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
        management = db.scalar(
            select(PositionManagementState).where(
                PositionManagementState.entry_trade_id == target_entry_id
            )
        )
        now = datetime.now(UTC)
        for row in rows:
            weight = max(0.0, row.allocation_weight) / total_weight
            entry = db.get(Trade, row.entry_trade_id)
            attributed_pnl = total_pnl * weight
            capital = float(entry.quote_amount if entry is not None else 0.0)
            take_profit = row.entry_take_profit
            if take_profit is None and entry is not None:
                take_profit = entry.entry_take_profit
            stop_loss = row.entry_stop_loss
            if stop_loss is None and entry is not None:
                stop_loss = entry.entry_stop_loss
            row.exit_trade_id = exit_trade.id
            row.status = "CLOSED"
            row.realized_pnl = attributed_pnl
            row.realized_return = attributed_pnl / capital if capital > 0 else 0.0
            row.hit_target, row.net_positive = outcome_labels(
                row.signal_action,
                float(exit_price) if exit_price is not None else None,
                float(take_profit) if take_profit is not None else None,
                attributed_pnl,
                stop_loss=float(stop_loss) if stop_loss is not None else None,
                bars=bars,
                management=management,
            )
            row.closed_at = now
            db.add(row)
        db.commit()


@dataclass(frozen=True, slots=True)
class ProbabilityEstimate:
    """One calibrated probability, with the evidence behind it.

    ``source`` is ``"cell"`` when the (strategy, timeframe, regime, version)
    cell has enough closed trades, and ``"neutral"`` otherwise. A neutral value
    is 0.5 and must never be presented as a measured rate.
    """

    strategy_id: str
    value: float
    sample_size: int
    source: str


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

    def cell_estimates(
        self,
        db: Session,
        *,
        timeframe: str,
        regime: str,
        strategy_ids: list[str] | None = None,
        minimum_samples: int = 30,
        strategy_version: str = STRATEGY_SET_VERSION,
    ) -> dict[str, ProbabilityEstimate]:
        """Hit rate per strategy for one timeframe and regime, with sample size.

        The label is ``hit_target`` (take profit reached before the exit), not
        profit. Rows from another rule-set version are ignored, so a tuned
        strategy starts a new cell instead of inheriting old outcomes.
        """
        query = (
            select(
                StrategyTradeAttribution.strategy_id,
                func.count(StrategyTradeAttribution.id),
                func.sum(case((StrategyTradeAttribution.hit_target.is_(True), 1), else_=0)),
            )
            .where(
                StrategyTradeAttribution.status == "CLOSED",
                StrategyTradeAttribution.hit_target.is_not(None),
                StrategyTradeAttribution.timeframe == timeframe,
                StrategyTradeAttribution.regime == regime,
                StrategyTradeAttribution.strategy_version == strategy_version,
            )
            .group_by(StrategyTradeAttribution.strategy_id)
        )
        if strategy_ids:
            query = query.where(StrategyTradeAttribution.strategy_id.in_(strategy_ids))
        rows = db.execute(query).all()
        measured = {
            str(strategy_id): (int(samples or 0), int(wins or 0))
            for strategy_id, samples, wins in rows
            if is_strategy_signal(str(strategy_id))
        }
        wanted = strategy_ids or sorted(measured)
        estimates: dict[str, ProbabilityEstimate] = {}
        for strategy_id in wanted:
            samples, wins = measured.get(strategy_id, (0, 0))
            if samples >= minimum_samples:
                estimates[strategy_id] = ProbabilityEstimate(
                    strategy_id=str(strategy_id),
                    value=round((wins + 0.5) / (samples + 1.0), 4),
                    sample_size=samples,
                    source="cell",
                )
            else:
                estimates[str(strategy_id)] = ProbabilityEstimate(
                    strategy_id=str(strategy_id),
                    value=0.5,
                    sample_size=samples,
                    source="neutral",
                )
        return estimates

    def gate_probabilities(
        self,
        estimates: dict[str, ProbabilityEstimate],
        strategy_ids: list[str],
    ) -> dict[str, float] | None:
        """Return measured probabilities, or None to keep using mean confidence.

        The policy is all-or-nothing: every contributing strategy must have a
        full cell. A partial set would mix a measured rate with a guess inside
        one expected-value calculation.
        """
        if not strategy_ids:
            return None
        values: dict[str, float] = {}
        for strategy_id in strategy_ids:
            estimate = estimates.get(strategy_id)
            if estimate is None or estimate.source != "cell":
                return None
            values[strategy_id] = estimate.value
        return values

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
