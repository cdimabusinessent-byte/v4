from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, RiskDecisionRecord
from app.services.central_risk import CentralRiskController
from app.services.portfolio_allocation import PortfolioRiskAllocator
from app.services.trading import TradingService
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest


def test_signed_currency_exposure_and_risk_budget_allocation() -> None:
    allocator = PortfolioRiskAllocator()
    exposure = allocator.signed_currency_exposure(
        [
            {"symbol": "EURUSD", "quantity": 10_000, "price": 1.1},
            {"symbol": "USDJPY", "quantity": -5_000, "price": 150},
        ]
    )
    assert exposure["EUR"] == 10_000
    assert exposure["USD"] == -16_000
    assert exposure["JPY"] == 750_000

    allocation = allocator.allocate(
        {"trend": 1.0, "mean-reversion": 0.5},
        {"trend": 0.2, "mean-reversion": 0.1},
        1000,
    )
    assert allocation.weights == {"trend": 0.5, "mean-reversion": 0.5}
    assert sum(allocation.risk_budgets.values()) == 1000


def test_central_risk_decision_is_structured_and_persistent() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    controller = CentralRiskController()
    with Session(engine) as db:
        decision = controller.from_block_reason("Risk block: emergency entry halt is active.")
        row = controller.persist(
            db,
            account_scope="mt5:test",
            execution_symbol="EURUSD",
            action="BUY",
            decision=decision,
        )
        assert row.approved is False
        assert '"rule": "emergency_stop"' in row.rules_json
        assert db.query(RiskDecisionRecord).count() == 1


@pytest.mark.asyncio
async def test_marginal_var_gate_blocks_risk_worsening_entry() -> None:
    service = TradingService.__new__(TradingService)
    service.settings = SimpleNamespace(
        risk_correlation_cap=0.0,
        risk_portfolio_var_limit_pct=0.0,
        risk_portfolio_es_limit_pct=0.0,
        risk_max_marginal_var_increase_pct=0.1,
        risk_var_lookback_candles=30,
        risk_var_confidence=0.95,
        trade_amount_usdt=100.0,
    )
    service._build_portfolio_exposure_map = AsyncMock(return_value={"SAFE": 100.0, "RISKY": 100.0})
    risky = [-0.04 if index % 3 == 0 else 0.02 for index in range(30)]
    service._build_symbol_returns_map = AsyncMock(return_value={"SAFE": [0.0] * 30, "RISKY": risky})
    snapshot = SimpleNamespace(execution_symbol="RISKY", suggested_action="BUY")

    reason = await service._portfolio_risk_block_reason(None, snapshot)

    assert reason is not None
    assert "marginal portfolio contribution" in reason.lower()
