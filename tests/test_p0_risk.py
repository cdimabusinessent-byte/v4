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


def test_risk_pct_drives_position_size_and_respects_the_cap() -> None:
    common = {
        "equity": 10_000,
        "entry_price": 1.1000,
        "stop_loss": 1.0950,
        "configured_max_lots": 1.0,
        "specifications": {
            "trade_tick_size": 0.0001,
            "trade_tick_value_loss": 10.0,
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
        },
    }
    half = Mt5PositionSizer().calculate(risk_pct=0.5, max_risk_pct=1.0, **common)
    full = Mt5PositionSizer().calculate(risk_pct=1.0, max_risk_pct=1.0, **common)

    assert half.volume_lots == Decimal("0.1")
    assert full.volume_lots == Decimal("0.2")
    assert full.estimated_loss_at_stop == 100.0


def test_risk_max_per_trade_pct_rejects_oversized_risk() -> None:
    try:
        Mt5PositionSizer().calculate(
            equity=10_000,
            entry_price=1.1000,
            stop_loss=1.0950,
            risk_pct=1.5,
            configured_max_lots=1.0,
            specifications={
                "trade_tick_size": 0.0001,
                "trade_tick_value_loss": 10.0,
                "volume_min": 0.01,
                "volume_max": 100.0,
                "volume_step": 0.01,
            },
            max_risk_pct=1.0,
        )
    except ValueError as exc:
        assert "hard cap" in str(exc)
    else:
        raise AssertionError("Oversized risk was accepted")


async def test_trading_service_passes_risk_pct_and_hard_cap_to_sizing() -> None:
    from app.services.trading import TradingService
    from test_trading import AlwaysBuyEngine, FakeMt5Client, build_session

    closes = [100 - index for index in range(16)]
    db = build_session()
    try:
        settings = Settings(
            database_url="sqlite:///:memory:",
            trading_symbol="GBPUSDm",
            market_data_provider="mt5",
            execution_provider="mt5",
            mt5_symbol="GBPUSDm",
            mt5_symbols="GBPUSDm",
            mt5_volume_lots=1.0,
            dry_run=True,
            risk_mt5_per_trade_pct=0.5,
            risk_max_per_trade_pct=1.0,
        )
        service = TradingService(settings, mt5_client=FakeMt5Client(closes))
        service.strategy_engine = AlwaysBuyEngine()
        snapshot = await service.build_snapshot(db)

        assert await service._resolve_mt5_lot_volume(snapshot) == Decimal("0.11")

        settings.risk_mt5_per_trade_pct = 1.5
        try:
            await service._resolve_mt5_lot_volume(snapshot)
        except ValueError as exc:
            assert "hard cap" in str(exc)
        else:
            raise AssertionError("Oversized risk was accepted by trading service")
    finally:
        db.close()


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
