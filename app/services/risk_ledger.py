from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AccountRiskLedger, Trade


class RiskLedgerService:
    """Persists account equity anchors and evaluates entry-only loss limits."""

    def evaluate_entry(
        self,
        db: Session,
        *,
        account_scope: str,
        equity: float,
        settings: Settings,
        now: datetime | None = None,
    ) -> str | None:
        if equity <= 0:
            return "Risk block: account equity is unavailable or non-positive."

        timestamp = now or datetime.now(UTC)
        day_key = timestamp.date().isoformat()
        iso_year, iso_week, _ = timestamp.isocalendar()
        week_key = f"{iso_year}-W{iso_week:02d}"
        row = db.get(AccountRiskLedger, account_scope)
        losses = self._consecutive_losses(db)
        if row is None:
            row = AccountRiskLedger(
                account_scope=account_scope,
                current_day=day_key,
                current_week=week_key,
                day_start_equity=equity,
                week_start_equity=equity,
                high_water_equity=equity,
                current_equity=equity,
                consecutive_losses=losses,
                updated_at=timestamp,
            )
        else:
            if row.current_day != day_key:
                row.current_day = day_key
                row.day_start_equity = equity
            if row.current_week != week_key:
                row.current_week = week_key
                row.week_start_equity = equity
            row.high_water_equity = max(row.high_water_equity, equity)
            row.current_equity = equity
            row.consecutive_losses = losses
            row.updated_at = timestamp
        db.add(row)
        db.commit()
        db.refresh(row)

        daily_loss = self._loss_pct(row.day_start_equity, equity)
        weekly_loss = self._loss_pct(row.week_start_equity, equity)
        total_drawdown = self._loss_pct(row.high_water_equity, equity)
        daily_limit = max(0.0, float(settings.risk_daily_loss_limit_pct))
        kill_limit = max(daily_limit, float(settings.risk_daily_loss_kill_switch_pct))
        weekly_limit = max(0.0, float(settings.risk_weekly_loss_limit_pct))
        drawdown_limit = max(0.0, float(settings.risk_total_drawdown_limit_pct))
        loss_streak_limit = max(0, int(settings.risk_max_consecutive_losses))

        if kill_limit > 0 and daily_loss >= kill_limit:
            return f"Risk block: durable daily kill switch {daily_loss:.2f}% >= {kill_limit:.2f}%."
        if daily_limit > 0 and daily_loss >= daily_limit:
            return f"Risk block: durable daily loss {daily_loss:.2f}% >= {daily_limit:.2f}%."
        if weekly_limit > 0 and weekly_loss >= weekly_limit:
            return f"Risk block: durable weekly loss {weekly_loss:.2f}% >= {weekly_limit:.2f}%."
        if drawdown_limit > 0 and total_drawdown >= drawdown_limit:
            return f"Risk block: durable total drawdown {total_drawdown:.2f}% >= {drawdown_limit:.2f}%."
        if loss_streak_limit > 0 and losses >= loss_streak_limit:
            return f"Risk block: consecutive losses {losses} reached limit {loss_streak_limit}."
        return None

    @staticmethod
    def _loss_pct(anchor: float, equity: float) -> float:
        return max(0.0, ((anchor - equity) / anchor) * 100.0) if anchor > 0 else 0.0

    @staticmethod
    def _consecutive_losses(db: Session) -> int:
        rows = db.scalars(
            select(Trade)
            .where(
                Trade.side == "SELL",
                Trade.status.in_(["FILLED", "SIMULATED"]),
                Trade.realized_pnl.is_not(None),
            )
            .order_by(desc(Trade.created_at), desc(Trade.id))
            .limit(100)
        ).all()
        count = 0
        for trade in rows:
            if float(trade.realized_pnl or 0.0) >= 0:
                break
            count += 1
        return count
