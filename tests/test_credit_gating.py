"""Credit gating checks for trading paths."""

import asyncio
from sqlalchemy import select

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.models import Base, TenantRuntimeState
from app.services.credits import balance, consume_credits, cost_for
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.tenancy import TenantScope
from app.services.trading import TradingService
from app.services.binance import SymbolRules
from app.services.trading import MarketSnapshot


def _database():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(db):
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="credit-gate@example.com",
            password="password123",
            display_name="credit",
            device_name="test",
        ),
    )
    db.commit()
    from app.models import AppUser

    user = db.scalar(select(AppUser).where(AppUser.email == "credit-gate@example.com"))
    return user.tenant_id


def _buy_snapshot():
    return MarketSnapshot(
        signal_symbol="BTCUSDT",
        market_data_symbol="BTCUSDT",
        execution_symbol="BTCUSDm",
        market_data_provider="binance",
        latest_price=85.0,
        rsi=25.0,
        position_quantity=0.0,
        suggested_action="BUY",
        rules=SymbolRules(
            symbol="BTCUSDm",
            base_asset="BTC",
            quote_asset="USD",
            step_size=__import__("decimal").Decimal("0.0001"),
            min_qty=__import__("decimal").Decimal("0.0001"),
            min_notional=__import__("decimal").Decimal("5"),
        ),
    )


def test_signal_processing_blocked_when_trading_credits_empty():
    db, _ = _database()
    tenant_id = _register(db)
    scope = TenantScope(tenant_id=tenant_id)
    # Drain all trading credits.
    signal_credit = cost_for("signal_process")
    current = balance(db, scope, signal_credit.bucket)
    if current > 0:
        consume_credits(db, scope, signal_credit.bucket, current, "drain")
    db.commit()

    settings = Settings(database_url="sqlite:///:memory:", trading_symbol="BTCUSDT", dry_run=True)
    service = TradingService(settings)
    result = asyncio.run(
        service._evaluate_execution_block_reason(db, _buy_snapshot(), scope=scope)
    )
    assert result is not None
    assert "Credit block" in result and "signal processing" in result
    db.close()


def test_live_order_submission_blocked_when_insufficient_credits():
    db, _ = _database()
    tenant_id = _register(db)
    scope = TenantScope(tenant_id=tenant_id)
    # Leave enough for signal processing (10) but not for live submit (25).
    signal_credit = cost_for("signal_process")
    live_credit = cost_for("live_order_submit")
    current = balance(db, scope, signal_credit.bucket)
    target = signal_credit.cost + 5  # enough for signal, not enough for live submit
    if current > target:
        consume_credits(db, scope, signal_credit.bucket, current - target, "drain")
    db.commit()

    settings = Settings(
        database_url="sqlite:///:memory:",
        trading_symbol="BTCUSDT",
        dry_run=False,
        binance_api_key="key",
        binance_api_secret="secret",
        live_trading_armed=True,
    )
    service = TradingService(settings)
    result = asyncio.run(
        service._evaluate_execution_block_reason(db, _buy_snapshot(), scope=scope)
    )
    assert result is not None
    assert "Credit block" in result and "live order submission" in result
    db.close()