"""Auto-suspend a setup after enough closed trades with negative expectancy.

Plan point 7: group closed attributed trades by
(strategy, timeframe, regime, version), require at least N closed trades,
and suspend the strategy through StrategyGovernanceService when the cell's
net expectancy is at or below zero (or profit factor is below the limit).
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import StrategyRegistry, StrategyTradeAttribution
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle


class SetupAutoSuspendService:
    def __init__(
        self,
        settings: Any | None = None,
        governance: StrategyGovernanceService | None = None,
        audit: Callable[[str, str, dict[str, Any]], None] | None = None,
        notify: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.governance = governance or StrategyGovernanceService(settings)
        self.audit = audit
        self.notify = notify
        self.min_trades = max(1, int(getattr(settings, "auto_suspend_min_trades", 25)))
        self.min_profit_factor = max(
            0.0, float(getattr(settings, "auto_suspend_min_profit_factor", 1.0))
        )
        self.expectancy_threshold = float(
            getattr(settings, "auto_suspend_net_expectancy_threshold", 0.0)
        )
        self.enabled = bool(getattr(settings, "auto_suspend_enabled", False))

    def _cell_key(self, row: StrategyTradeAttribution) -> tuple[str, str, str, str]:
        return (
            str(row.strategy_id),
            str(row.timeframe),
            str(row.regime),
            str(row.strategy_version or ""),
        )

    def _expectancy(self, rows: list[StrategyTradeAttribution]) -> float:
        values: list[float] = []
        for row in rows:
            if row.realized_return is not None:
                values.append(float(row.realized_return))
            elif row.realized_pnl is not None:
                values.append(float(row.realized_pnl))
            else:
                values.append(1.0 if row.net_positive else -1.0)
        return sum(values) / len(values) if values else 0.0

    def _profit_factor(self, rows: list[StrategyTradeAttribution]) -> float:
        wins = 0.0
        losses = 0.0
        for row in rows:
            value = row.realized_return if row.realized_return is not None else (
                row.realized_pnl if row.realized_pnl is not None else (1.0 if row.net_positive else -1.0)
            )
            if value >= 0:
                wins += abs(value)
            else:
                losses += abs(value)
        if losses == 0:
            return float("inf") if wins > 0 else 0.0
        return wins / losses

    def evaluate(self, db: Session, tenant_id: str | None = None) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        query = select(StrategyTradeAttribution).where(
            StrategyTradeAttribution.status == "CLOSED",
        )
        if tenant_id is not None:
            query = query.where(StrategyTradeAttribution.tenant_id == tenant_id)
        rows = db.scalars(query).all()

        cells: dict[tuple[str, str, str, str], list[StrategyTradeAttribution]] = defaultdict(list)
        for row in rows:
            cells[self._cell_key(row)].append(row)

        actions: list[dict[str, Any]] = []
        for key, cell_rows in cells.items():
            if len(cell_rows) < self.min_trades:
                continue
            strategy_id, timeframe, regime, version = key
            expectancy = self._expectancy(cell_rows)
            profit_factor = self._profit_factor(cell_rows)
            bad = expectancy <= self.expectancy_threshold or profit_factor < self.min_profit_factor
            if not bad:
                continue
            reason = (
                f"Auto-suspended: {len(cell_rows)} closed trades in "
                f"{strategy_id}/{timeframe}/{regime} (version {version or 'n/a'}) "
                f"with net expectancy {expectancy:.4f} and profit factor {profit_factor:.4f}."
            )
            registry = db.get(StrategyRegistry, strategy_id)
            suspended = False
            if registry is not None:
                current = str(registry.lifecycle_stage)
                if current in {StrategyLifecycle.ACTIVE.value, StrategyLifecycle.UNDERPERFORMING.value, StrategyLifecycle.PAPER_TRADING.value}:
                    try:
                        self.governance.transition(
                            db, strategy_id=strategy_id, target=StrategyLifecycle.SUSPENDED, reason=reason
                        )
                        suspended = True
                    except ValueError:
                        suspended = False
            if suspended:
                if self.audit is not None:
                    try:
                        self.audit(str(tenant_id or "local"), strategy_id, {"reason": reason, "cell": list(key), "trade_count": len(cell_rows)})
                    except Exception:
                        pass
                if self.notify is not None:
                    try:
                        self.notify(str(tenant_id or "local"), strategy_id, reason)
                    except Exception:
                        pass
            action = {
                "strategy_id": strategy_id,
                "cell": {"timeframe": timeframe, "regime": regime, "version": version},
                "trade_count": len(cell_rows),
                "expectancy": round(expectancy, 6),
                "profit_factor": (None if profit_factor == float("inf") else round(profit_factor, 6)),
                "suspended": suspended,
                "reason": reason,
            }
            actions.append(action)
        return actions
