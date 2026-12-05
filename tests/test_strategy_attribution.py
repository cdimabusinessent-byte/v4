from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, StrategyTradeAttribution, Trade
from app.services.strategy_attribution import StrategyAttributionService, StrategyProbabilityCalibrator


def _trade(side: str, pnl: float | None = None) -> Trade:
    return Trade(
        symbol="EURUSD",
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        side=side,
        quantity=1,
        price=100,
        quote_amount=100,
        rsi_value=50,
        signal=side,
        status="FILLED",
        realized_pnl=pnl,
        is_dry_run=True,
    )


def test_strategy_outcomes_are_attributed_and_calibrated() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = StrategyAttributionService()
    calibrator = StrategyProbabilityCalibrator()
    with Session(engine) as db:
        entry = _trade("BUY")
        db.add(entry)
        db.commit()
        db.refresh(entry)
        service.record_entry(
            db,
            trade=entry,
            strategy_details=[
                {"name": "trend-following", "action": "BUY", "confidence": 0.75},
                {"name": "momentum", "action": "BUY", "confidence": 0.25},
            ],
            regime="trend",
            timeframe="1h",
            probabilities={"trend-following": 0.6, "momentum": 0.55},
        )
        exit_trade = _trade("SELL", pnl=20)
        db.add(exit_trade)
        db.commit()
        db.refresh(exit_trade)
        service.close_open(db, exit_trade=exit_trade)

        rows = db.query(StrategyTradeAttribution).order_by(StrategyTradeAttribution.strategy_id).all()
        assert len(rows) == 2
        assert all(row.status == "CLOSED" and row.exit_trade_id == exit_trade.id for row in rows)
        assert round(sum(float(row.realized_pnl or 0) for row in rows), 8) == 20
        assert calibrator.probabilities(db, ["trend-following"], minimum_samples=2)["trend-following"] == 0.5
