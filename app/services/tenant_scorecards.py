"""Per-tenant scorecards per strategy config (TODO item 15, Phase 2).

A scorecard is a saved results snapshot built from closed trades only.

Rules:

* One scorecard per strategy config version. The beacon default track reads
  live trades only. A user paper track reads paper trades only. A user live
  track reads live trades only and stays apart from the beacon default.
* Paper trades and live trades never mix in one scorecard. Two configs never
  mix in one scorecard.
* Paper scorecards carry the simulated-results disclaimer.
* A scorecard needs a minimum number of closed trades before it counts as
  evidence. The default minimum is 30.

The scorecard is built on read. The first read for a config version saves one
row. Later reads reuse that row. Editing a config raises its version, so the
next read builds a fresh scorecard for the new version. Old version rows stay
saved for history.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import StrategyConfig, TenantStrategyScorecard, Trade
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.performance import calculate_performance
from app.services.tenancy import TenantScope, set_database_tenant

DEFAULT_MINIMUM_CLOSED_TRADES = 30
CLOSED_STATUSES = ("FILLED", "SIMULATED")


class TenantScorecardError(ValueError):
    """A tenant scorecard request cannot be done."""


class TenantScorecardService:
    def __init__(self, settings: Settings | None = None) -> None:
        minimum = DEFAULT_MINIMUM_CLOSED_TRADES
        if settings is not None:
            raw = getattr(settings, "tenant_scorecard_min_closed_trades", None)
            if raw is not None:
                try:
                    minimum = int(raw)
                except (TypeError, ValueError):
                    minimum = DEFAULT_MINIMUM_CLOSED_TRADES
        self.minimum_closed_trades = max(1, minimum)

    def get_scorecard(
        self, db: Session, scope: TenantScope, strategy_config_id: int
    ) -> dict[str, Any]:
        """Return the saved scorecard for the config's current version, or build it."""
        set_database_tenant(db, scope.tenant_id)
        config = self._get_config(db, scope, strategy_config_id)
        version = int(config.version or 1)
        existing = db.scalar(
            select(TenantStrategyScorecard).where(
                TenantStrategyScorecard.tenant_id == scope.tenant_id,
                TenantStrategyScorecard.strategy_config_id == config.id,
                TenantStrategyScorecard.config_version == version,
                TenantStrategyScorecard.track == config.track,
            )
        )
        if existing is not None:
            return self.serialize(existing)
        return self.serialize(self._build_and_save(db, config))

    def refresh_scorecard(
        self, db: Session, scope: TenantScope, strategy_config_id: int
    ) -> dict[str, Any]:
        """Rebuild the scorecard for the config's current version from its trades."""
        set_database_tenant(db, scope.tenant_id)
        config = self._get_config(db, scope, strategy_config_id)
        version = int(config.version or 1)
        existing = db.scalar(
            select(TenantStrategyScorecard).where(
                TenantStrategyScorecard.tenant_id == scope.tenant_id,
                TenantStrategyScorecard.strategy_config_id == config.id,
                TenantStrategyScorecard.config_version == version,
                TenantStrategyScorecard.track == config.track,
            )
        )
        if existing is None:
            return self.serialize(self._build_and_save(db, config))
        trades = self._closed_trades(db, config)
        metrics = calculate_performance([row[1] for row in trades])
        now = datetime.now(UTC)
        existing.sample_size = metrics.sample_size
        existing.total_return_pct = metrics.total_return_pct
        existing.expectancy = metrics.expectancy
        existing.sharpe_ratio = metrics.sharpe_ratio
        existing.sortino_ratio = metrics.sortino_ratio
        existing.profit_factor = metrics.profit_factor
        existing.win_rate_pct = metrics.win_rate_pct
        existing.average_win = metrics.average_win
        existing.average_loss = metrics.average_loss
        existing.max_drawdown_pct = metrics.max_drawdown_pct
        existing.maximum_consecutive_losses = metrics.maximum_consecutive_losses
        existing.total_realized_pnl = round(sum(row[2] for row in trades), 8)
        existing.total_fees = round(sum(row[3] for row in trades), 8)
        existing.has_enough_evidence = metrics.sample_size >= self.minimum_closed_trades
        existing.metadata_json = json.dumps(self._metadata(config, metrics.sample_size))
        existing.evaluated_at = now
        existing.updated_at = now
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return self.serialize(existing)

    def list_scorecards(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        """One current scorecard for every config of this tenant."""
        set_database_tenant(db, scope.tenant_id)
        configs = db.scalars(
            select(StrategyConfig)
            .where(StrategyConfig.tenant_id == scope.tenant_id)
            .order_by(StrategyConfig.track.asc(), StrategyConfig.id.asc())
        ).all()
        return [self.get_scorecard(db, scope, int(config.id)) for config in configs]

    def _build_and_save(self, db: Session, config: StrategyConfig) -> TenantStrategyScorecard:
        trades = self._closed_trades(db, config)
        metrics = calculate_performance([row[1] for row in trades])
        now = datetime.now(UTC)
        stage = (
            "PAPER_TRADING"
            if config.track == StrategyConfig.TRACK_USER_PAPER
            else "ACTIVE"
        )
        row = TenantStrategyScorecard(
            tenant_id=config.tenant_id,
            strategy_config_id=int(config.id),
            config_version=int(config.version or 1),
            track=config.track,
            evaluation_stage=stage,
            sample_size=metrics.sample_size,
            total_return_pct=metrics.total_return_pct,
            expectancy=metrics.expectancy,
            sharpe_ratio=metrics.sharpe_ratio,
            sortino_ratio=metrics.sortino_ratio,
            profit_factor=metrics.profit_factor,
            win_rate_pct=metrics.win_rate_pct,
            average_win=metrics.average_win,
            average_loss=metrics.average_loss,
            max_drawdown_pct=metrics.max_drawdown_pct,
            maximum_consecutive_losses=metrics.maximum_consecutive_losses,
            total_realized_pnl=round(sum(item[2] for item in trades), 8),
            total_fees=round(sum(item[3] for item in trades), 8),
            has_enough_evidence=metrics.sample_size >= self.minimum_closed_trades,
            metadata_json=json.dumps(self._metadata(config, metrics.sample_size)),
            evaluated_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def _closed_trades(self, db: Session, config: StrategyConfig) -> list[tuple[int, float, float, float]]:
        """Closed sell trades for one config and one track only.

        Returns ``(trade_id, return_fraction, realized_pnl, fee)`` rows in
        close order. A sell with no realized profit number is skipped, so a
        scorecard never guesses a result.
        """
        statement = (
            select(Trade)
            .where(
                Trade.tenant_id == config.tenant_id,
                Trade.strategy_config_id == config.id,
                Trade.side == "SELL",
                Trade.status.in_(CLOSED_STATUSES),
                Trade.realized_pnl.is_not(None),
            )
            .order_by(Trade.created_at.asc(), Trade.id.asc())
        )
        if config.track == StrategyConfig.TRACK_USER_PAPER:
            statement = statement.where(Trade.is_dry_run.is_(True))
        else:
            # The live track counts live trades only. Paper trades tagged
            # with a live config id must never enter a live scorecard.
            statement = statement.where(Trade.is_dry_run.is_(False))
        rows: list[tuple[int, float, float, float]] = []
        for trade in db.scalars(statement).all():
            pnl = float(trade.realized_pnl or 0.0)
            pct = trade.realized_pnl_pct
            if pct is not None:
                fraction = float(pct) / 100.0
            else:
                basis = float(trade.quote_amount or 0.0)
                fraction = pnl / basis if basis > 0 else 0.0
            rows.append((int(trade.id), fraction, pnl, float(trade.fee_amount or 0.0)))
        return rows

    def _metadata(self, config: StrategyConfig, sample_size: int) -> dict[str, Any]:
        try:
            names = json.loads(config.strategy_names or "[]")
        except ValueError:
            names = []
        return {
            "config_name": config.name,
            "strategy_names": names,
            "track": config.track,
            "minimum_closed_trades": self.minimum_closed_trades,
            "closed_trades": sample_size,
            "simulated": config.track == StrategyConfig.TRACK_USER_PAPER,
        }

    def _get_config(self, db: Session, scope: TenantScope, strategy_config_id: int) -> StrategyConfig:
        config = db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.id == strategy_config_id,
                StrategyConfig.tenant_id == scope.tenant_id,
            )
        )
        if config is None:
            raise TenantScorecardError("Strategy config not found.")
        return config

    @staticmethod
    def serialize(row: TenantStrategyScorecard) -> dict[str, Any]:
        try:
            metadata = json.loads(row.metadata_json or "{}")
        except ValueError:
            metadata = {}
        simulated = row.track == StrategyConfig.TRACK_USER_PAPER
        return {
            "id": row.id,
            "strategy_config_id": row.strategy_config_id,
            "config_version": row.config_version,
            "track": row.track,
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
            "total_realized_pnl": row.total_realized_pnl,
            "total_fees": row.total_fees,
            "has_enough_evidence": bool(row.has_enough_evidence),
            "minimum_closed_trades": metadata.get("minimum_closed_trades"),
            "simulated": simulated,
            "disclaimer": PAPER_DISCLAIMER if simulated else None,
            "metadata": metadata,
            "evaluated_at": row.evaluated_at.isoformat() if row.evaluated_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
