from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Trade
from app.services.trade_accounting import TradeAccountingService


def test_fifo_accounting_separates_realized_exit_outcome() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            Trade(
                symbol="EURUSD",
                execution_symbol="EURUSD",
                side="BUY",
                quantity=2,
                price=100,
                quote_amount=200,
                fee_amount=2,
                rsi_value=50,
                signal="BUY",
                status="FILLED",
                is_dry_run=False,
            )
        )
        db.commit()
        pnl, pnl_pct = TradeAccountingService.realized_pnl_for_sell(
            db,
            signal_symbol="EURUSD",
            execution_symbol="EURUSD",
            sell_quantity=1,
            sell_quote_amount=110,
            sell_fee_amount=1,
        )
        assert pnl == 8
        assert round(pnl_pct, 4) == 7.9208
