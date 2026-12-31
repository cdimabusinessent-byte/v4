from __future__ import annotations

from datetime import UTC, datetime
from typing import Union

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AccountRiskLedger, RiskHistorySnapshot, Trade
from app.services.tenancy import PlatformScope, TenantScope


Scope = Union[TenantScope, PlatformScope]


class RiskLedgerService:
    """Persists account equity anchors and evaluates entry-only loss limits."""

    def evaluate_entry(
        self,
        db: Session,
        scope: Scope,
        *,
        account_scope: str,
        equity: float,
        settings: Settings,
        now: datetime | None = None,
    ) -> str | None:
        if equity <= 0:
            return "Risk block: account equity is unavailable or non-positive."

        # Qualify account_scope with tenant_id for tenant-scoped lookups
        qualified_account_scope = f"{scope.tenant_id}:{account_scope}" if scope.tenant_id != "platform" else account_scope

        timestamp = now or datetime.now(UTC)
        day_key = timestamp.date().isoformat()
        iso_year, iso_week, _ = timestamp.isocalendar()
        week_key = f"{iso_year}-W{iso_week:02d}"
        row = db.get(AccountRiskLedger, qualified_account_scope)
        losses = self._consecutive_losses(db, scope)
        if row is None:
            row = AccountRiskLedger(
                account_scope=qualified_account_scope,
                tenant_id=scope.tenant_id,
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
        try:
            snapshot = db.scalar(
                select(RiskHistorySnapshot).where(
                    RiskHistorySnapshot.tenant_id == scope.tenant_id,
                    RiskHistorySnapshot.account_scope == qualified_account_scope,
                    RiskHistorySnapshot.day_key == day_key,
                )
            )
            if snapshot is None:
                snapshot = RiskHistorySnapshot(
                    tenant_id=scope.tenant_id,
                    account_scope=qualified_account_scope,
                    day_key=day_key,
                )
                db.add(snapshot)
            snapshot.daily_loss_pct = round(daily_loss, 4)
            snapshot.drawdown_pct = round(total_drawdown, 4)
            snapshot.equity = equity
            snapshot.updated_at = timestamp
            db.commit()
        except Exception:
            db.rollback()
        daily_limit = max(0.0, float(settings.risk_daily_loss_limit_pct))
        kill_limit = max(daily_limit, float(settings.risk_daily_loss_kill_switch_pct))
        weekly_limit = max(0.0, float(settings.risk_weekly_loss_limit_pct))
        drawdown_limit = max(0.0, float(settings.risk_total_drawdown_limit_pct))
        loss_streak_limit = max(0, int(settings.risk_max_consecutive_losses))

        if kill_limit > 0 and daily_loss >= kill_limit:
            self._emit_daily_loss_event(db, scope, settings, timestamp)
            return f"Risk block: durable daily kill switch {daily_loss:.2f}% >= {kill_limit:.2f}%."
        if daily_limit > 0 and daily_loss >= daily_limit:
            self._emit_daily_loss_event(db, scope, settings, timestamp)
            return f"Risk block: durable daily loss {daily_loss:.2f}% >= {daily_limit:.2f}%."
        if weekly_limit > 0 and weekly_loss >= weekly_limit:
            return f"Risk block: durable weekly loss {weekly_loss:.2f}% >= {weekly_limit:.2f}%."
        if drawdown_limit > 0 and total_drawdown >= drawdown_limit:
            return f"Risk block: durable total drawdown {total_drawdown:.2f}% >= {drawdown_limit:.2f}%."
        if loss_streak_limit > 0 and losses >= loss_streak_limit:
            return f"Risk block: consecutive losses {losses} reached limit {loss_streak_limit}."
        return None

    @staticmethod
    def _emit_daily_loss_event(db: Session, scope: Scope, settings: Settings, now: datetime | None) -> None:
        if scope.tenant_id == "platform":
            return
        if not bool(getattr(settings, "ai_companion_proactive_enabled", False)):
            return
        try:
            from app.services.ai_proactive import AiProactiveService

            AiProactiveService(settings).emit_event(
                db,
                TenantScope(tenant_id=str(scope.tenant_id)),
                "daily_loss_limit",
                now=now,
            )
        except Exception:
            db.rollback()

    @staticmethod
    def _loss_pct(anchor: float, equity: float) -> float:
        return max(0.0, ((anchor - equity) / anchor) * 100.0) if anchor > 0 else 0.0

    @staticmethod
    def _consecutive_losses(db: Session, scope: Scope) -> int:
        rows = db.scalars(
            select(Trade)
            .where(
                Trade.tenant_id == scope.tenant_id,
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