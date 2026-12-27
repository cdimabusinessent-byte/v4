"""RUN_CYCLE runs every saved pair for a live plan, one cycle for paper."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base
from app.services.plans import apply_plan
from app.services.tenant_runtime import TenantRuntimeService
from app.services.tenancy import TenantScope


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


class FakeTrading:
    """Records which cycle call each pair received."""

    def __init__(self, fail_symbols: set[str] | None = None) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self.request_ids: list[str | None] = []
        self.fail_symbols = fail_symbols or set()

    async def run_cycle(self, db: Session, request_id: str | None = None, scope=None) -> dict:
        self.calls.append(("single", None))
        self.request_ids.append(request_id)
        return {"mode": "single"}

    async def run_cycle_for_symbol(
        self, db: Session, symbol: str, request_id: str | None = None, scope=None
    ) -> dict:
        self.calls.append(("symbol", symbol))
        self.request_ids.append(request_id)
        if symbol in self.fail_symbols:
            raise RuntimeError(f"no market data for {symbol}")
        return {"symbol": symbol}


async def run_command(plan: str, symbols: list[str], trading: FakeTrading | None = None):
    db = make_db()
    tenant_id = f"tenant-{plan.lower()}-{len(symbols)}"
    apply_plan(db, tenant_id, plan)
    db.commit()
    runtime = TenantRuntimeService()
    scope = TenantScope(tenant_id=tenant_id, actor_user_id=1)
    if symbols:
        runtime.enqueue(db, scope, "SET_PAIRS", {"symbols": symbols}, "pairs-1")
    runtime.enqueue(db, scope, "RUN_CYCLE", {}, "run-1")
    trading = trading or FakeTrading()
    receipt = await runtime.process_next(db, scope, trading)
    assert receipt is not None
    assert receipt["status"] == "COMPLETED", receipt["error"]
    return trading, receipt, db


async def test_live_plan_runs_every_saved_pair():
    trading, receipt, db = await run_command("DESK", ["EURUSDz", "GBPUSDz", "USDJPYz"])

    assert trading.calls == [
        ("symbol", "EURUSDz"),
        ("symbol", "GBPUSDz"),
        ("symbol", "USDJPYz"),
    ]
    assert receipt["result"]["mode"] == "multi-symbol"
    assert receipt["result"]["symbols"] == ["EURUSDz", "GBPUSDz", "USDJPYz"]
    assert receipt["result"]["errors"] == {}
    # Each pair carries its own request id, so no two pairs share a request.
    assert len({item for item in trading.request_ids}) == 3
    db.close()


async def test_paper_plan_keeps_one_cycle():
    trading, receipt, db = await run_command("PAPER", ["EURUSDz", "GBPUSDz", "USDJPYz"])

    assert trading.calls == [("single", None)]
    assert receipt["result"] is None or receipt["result"].get("mode") != "multi-symbol"
    db.close()


async def test_live_plan_without_saved_pairs_runs_the_profile_symbol():
    trading, _receipt, db = await run_command("DESK", [])

    assert trading.calls == [("single", None)]
    db.close()


async def test_one_failing_pair_does_not_stop_the_rest():
    trading, receipt, db = await run_command(
        "TRADER", ["EURUSDz", "GBPUSDz", "USDJPYz"], FakeTrading(fail_symbols={"GBPUSDz"})
    )

    assert [item[1] for item in trading.calls] == ["EURUSDz", "GBPUSDz", "USDJPYz"]
    assert receipt["result"]["errors"] == {"GBPUSDz": "no market data for GBPUSDz"}
    assert [item["symbol"] for item in receipt["result"]["results"]] == ["EURUSDz", "USDJPYz"]
    db.close()
