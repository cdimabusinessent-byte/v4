from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base
from app.services.execution_costs import ExecutionCostService


def test_empirical_profile_uses_session_medians_and_sample_floor() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        timestamp = datetime(2026, 1, 1, 9, tzinfo=UTC)
        for spread, slippage, fee in [(2.0, 1.0, 4.0), (4.0, 3.0, 6.0), (100.0, 5.0, 8.0)]:
            profile = ExecutionCostService.record(
                db,
                provider="MT5",
                execution_symbol="EURUSD",
                spread_bps=spread,
                slippage_bps=slippage,
                fee_bps=fee,
                observed_at=timestamp,
            )
        db.commit()

        assert profile.sample_size == 3
        assert profile.median_spread_bps == 4.0
        assert profile.median_slippage_bps == 3.0
        assert profile.median_fee_bps == 6.0
        assert ExecutionCostService.resolve(
            db, provider="mt5", execution_symbol="EURUSD", session_label="LONDON", minimum_samples=4
        ) is None
        resolved = ExecutionCostService.resolve(
            db, provider="mt5", execution_symbol="EURUSD", session_label="LONDON", minimum_samples=3
        )
        assert resolved is not None
        assert resolved.id == profile.id
