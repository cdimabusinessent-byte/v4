from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Trade


class TradeAccountingService:
    """Broker-neutral FIFO realized-P&L accounting for confirmed sell fills."""

    @staticmethod
    def realized_pnl_for_sell(
        db: Session,
        *,
        signal_symbol: str,
        execution_symbol: str,
        sell_quantity: float,
        sell_quote_amount: float,
        sell_fee_amount: float,
        exclude_trade_id: int | None = None,
        tenant_id: str | None = None,
    ) -> tuple[float | None, float | None]:
        if sell_quantity <= 0:
            return None, None
        statement = select(Trade).where(
            func.coalesce(Trade.signal_symbol, Trade.symbol) == signal_symbol,
            func.coalesce(Trade.execution_symbol, Trade.symbol) == execution_symbol,
            Trade.side.in_(["BUY", "SELL"]),
            Trade.status.in_(["FILLED", "SIMULATED"]),
        )
        if tenant_id is not None:
            statement = statement.where(Trade.tenant_id == tenant_id)
        if exclude_trade_id is not None:
            statement = statement.where(Trade.id != exclude_trade_id)
        historical = list(db.scalars(statement.order_by(Trade.created_at.asc(), Trade.id.asc())))
        lots: list[dict[str, float]] = []
        for trade in historical:
            quantity = float(trade.quantity or 0.0)
            if quantity <= 0:
                continue
            if trade.side == "BUY":
                lots.append(
                    {
                        "remaining": quantity,
                        "unit_cost": (float(trade.quote_amount or 0.0) + float(trade.fee_amount or 0.0)) / quantity,
                    }
                )
                continue
            remaining = quantity
            for lot in lots:
                matched = min(float(lot["remaining"]), remaining)
                lot["remaining"] -= matched
                remaining -= matched
                if remaining <= 0:
                    break
        unit_proceeds = (max(0.0, sell_quote_amount) - max(0.0, sell_fee_amount)) / sell_quantity
        remaining, cost_basis, proceeds = sell_quantity, 0.0, 0.0
        for lot in lots:
            matched = min(float(lot["remaining"]), remaining)
            if matched <= 0:
                continue
            cost_basis += matched * float(lot["unit_cost"])
            proceeds += matched * unit_proceeds
            remaining -= matched
            if remaining <= 0:
                break
        if cost_basis <= 0:
            return None, None
        pnl = proceeds - cost_basis
        return round(pnl, 8), round(pnl / cost_basis * 100.0, 6)
