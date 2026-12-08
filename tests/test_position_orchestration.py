from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Base, Mt5ExecutionJob, PositionManagementState
from app.services.mt5_execution import Mt5ExecutionService
from app.services.position_management import PositionManagementService
from app.services.trading import TradingService
from app.services.tenancy import TenantScope


def _state(db: Session) -> PositionManagementState:
    state = PositionManagementState(
        entry_trade_id=99,
        execution_symbol="EURUSD",
        stage="OPEN",
        entry_price=100,
        initial_stop=95,
        current_stop=95,
        take_profit=115,
        initial_quantity=1,
        remaining_quantity=1,
        highest_price=100,
        policy_json='{"break_even_r":1,"partial_target_r":2,"partial_fraction":0.5,"trailing_distance_r":1,"maximum_holding_minutes":1440}',
        version=1,
        opened_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
    )
    db.add(state)
    db.commit()
    db.refresh(state)
    return state


def _service(result: dict) -> TradingService:
    service = TradingService.__new__(TradingService)
    service.settings = SimpleNamespace(
        can_place_live_orders=True,
        effective_execution_provider="mt5",
        mt5_runtime_owner_id="local",
    )
    service.position_management = PositionManagementService()
    service._latest_price_for_symbol = AsyncMock(return_value=105.0)
    service._resolve_mt5_long_position_to_close = AsyncMock(return_value={"ticket": 1234, "volume": 1.0})
    service._build_client_order_id = lambda *args: "management-order"
    service.mt5_execution = SimpleNamespace(
        amend_position_protection=AsyncMock(return_value=result),
        close_position=AsyncMock(return_value=result),
    )
    return service


@pytest.mark.asyncio
async def test_confirmed_broker_amendment_advances_management_state() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        state = _state(db)
        scope = TenantScope(tenant_id="local")
        result = await _service({"is_queued": False}).manage_open_positions(db, scope)
        db.refresh(state)
        assert result[0]["status"] == "CONFIRMED"
        assert result[0]["position_ticket"] == 1234
        assert state.current_stop == 100
        assert state.stage == "BREAK_EVEN"


@pytest.mark.asyncio
async def test_queued_broker_action_does_not_claim_local_confirmation() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        state = _state(db)
        scope = TenantScope(tenant_id="local")
        result = await _service({"is_queued": True}).manage_open_positions(db, scope)
        db.refresh(state)
        assert result[0]["status"] == "QUEUED"
        assert state.current_stop == 95
        assert state.version == 1


def test_queue_worker_applies_versioned_management_action_after_fill() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        state = _state(db)
        job = Mt5ExecutionJob(
            owner_id="local",
            client_order_id="management-1",
            execution_symbol="EURUSD",
            action="AMEND_PROTECTION",
            volume=0,
            position_ticket=1234,
            stop_loss=100,
            take_profit=115,
            management_state_id=state.id,
            management_expected_version=state.version,
            management_action="AMEND_STOP",
            status="CLAIMED",
        )
        db.add(job)
        db.commit()
        Mt5ExecutionService(Settings(dry_run=True)).complete_job(db, job, {"price": 105, "order": 88})
        db.refresh(state)
        assert job.status == "FILLED"
        assert state.current_stop == 100
        assert state.version == 2
