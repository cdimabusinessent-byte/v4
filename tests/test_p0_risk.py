from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AccountRiskLedger, Trade, Base
from app.services.position_sizing import Mt5PositionSizer
from app.services.risk_ledger import RiskLedgerService
from app.services.tenancy import TenantScope


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_mt5_position_sizing_uses_equity_stop_and_tick_economics() -> None:
    result = Mt5PositionSizer().calculate(
        equity=10_000,
        entry_price=1.1000,
        stop_loss=1.0950,
        risk_pct=0.5,
        configured_max_lots=1.0,
        specifications={
            "trade_tick_size": 0.0001,
            "trade_tick_value_loss": 10.0,
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
        },
    )
    assert result.volume_lots == Decimal("0.1")
    assert result.risk_budget == 50.0
    assert result.estimated_loss_at_stop == 50.0


def test_mt5_position_sizing_refuses_broker_minimum_that_exceeds_budget() -> None:
    try:
        Mt5PositionSizer().calculate(
            equity=100,
            entry_price=100,
            stop_loss=90,
            risk_pct=0.5,
            configured_max_lots=1,
            specifications={
                "trade_tick_size": 0.01,
                "trade_tick_value_loss": 10.0,
                "volume_min": 0.01,
                "volume_max": 100.0,
                "volume_step": 0.01,
            },
        )
    except ValueError as exc:
        assert "exceed the risk budget" in str(exc)
    else:
        raise AssertionError("Unsafe broker minimum was accepted")


def test_risk_ledger_persists_daily_weekly_drawdown_and_loss_streak() -> None:
    db = _session()
    settings = Settings(
        risk_daily_loss_limit_pct=3,
        risk_daily_loss_kill_switch_pct=4,
        risk_weekly_loss_limit_pct=6,
        risk_total_drawdown_limit_pct=10,
        risk_max_consecutive_losses=2,
    )
    service = RiskLedgerService()
    scope = TenantScope(tenant_id="local")
    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert service.evaluate_entry(db, scope, account_scope="acct", equity=1000, settings=settings, now=now) is None
    assert "daily loss" in service.evaluate_entry(
        db, scope, account_scope="acct", equity=969, settings=settings, now=now + timedelta(hours=1)
    ).lower()
    row = db.get(AccountRiskLedger, "local:acct")
    assert row is not None and row.day_start_equity == 1000

    for index in range(2):
        db.add(
            Trade(
                symbol="TEST",
                side="SELL",
                quantity=1,
                price=1,
                quote_amount=1,
                rsi_value=50,
                signal="SELL",
                status="FILLED",
                realized_pnl=-1,
                is_dry_run=True,
                created_at=now + timedelta(minutes=index),
            )
        )
    db.commit()
    row.day_start_equity = 1000
    db.commit()
    reason = service.evaluate_entry(db, scope, account_scope="acct", equity=1000, settings=settings, now=now + timedelta(hours=2))
    assert reason is not None and "consecutive losses" in reason.lower()
