from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Base, StrategyRegistry, StrategyTradeAttribution, Trade
from app.services.setup_auto_suspend import SetupAutoSuspendService
from app.services.strategy_governance import StrategyGovernanceService, StrategyLifecycle


def build_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def _ensure_registry(db: Session, strategy_id: str = "trend-following") -> None:
    db.add(
        StrategyRegistry(
            strategy_id=strategy_id,
            display_name=strategy_id,
            hypothesis="test",
            supported_timeframes='["1h"]',
            suitable_regimes='["trend"]',
            lifecycle_stage=StrategyLifecycle.ACTIVE.value,
            enabled_for_signals=True,
            status_reason="active",
        )
    )
    db.commit()


def _add_closed(db: Session, *, count: int, pnl: float, strategy_id: str = "trend-following", tenant_id: str = "local") -> None:
    for _ in range(count):
        trade = Trade(
            tenant_id=tenant_id,
            symbol="EURUSD",
            side="BUY",
            quantity=1,
            price=100,
            quote_amount=100,
            rsi_value=50,
            signal="BUY",
            status="FILLED",
            is_dry_run=True,
        )
        db.add(trade)
        db.commit()
        db.refresh(trade)
        db.add(
            StrategyTradeAttribution(
                tenant_id=tenant_id,
                entry_trade_id=trade.id,
                strategy_id=strategy_id,
                signal_action="BUY",
                raw_confidence=0.5,
                allocation_weight=1.0,
                calibrated_probability=0.5,
                regime="trend",
                timeframe="1h",
                status="CLOSED",
                realized_pnl=pnl,
                realized_return=pnl / 100.0,
                strategy_version="2026-12-17.33",
            )
        )
    db.commit()


def test_suspends_at_threshold_with_negative_expectancy() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=-1.0)
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    service = SetupAutoSuspendService(settings, governance=gov)
    actions = service.evaluate(db)
    assert len(actions) == 1
    assert actions[0]["suspended"] is True
    reg = db.get(StrategyRegistry, "trend-following")
    assert reg.lifecycle_stage == StrategyLifecycle.SUSPENDED.value
    db.close()


def test_no_suspend_below_threshold() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=24, pnl=-1.0)
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    service = SetupAutoSuspendService(settings, governance=gov)
    actions = service.evaluate(db)
    assert actions == []
    reg = db.get(StrategyRegistry, "trend-following")
    assert reg.lifecycle_stage == StrategyLifecycle.ACTIVE.value
    db.close()


def test_no_suspend_with_positive_expectancy() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=1.0)
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    service = SetupAutoSuspendService(settings, governance=gov)
    actions = service.evaluate(db)
    assert actions == []
    reg = db.get(StrategyRegistry, "trend-following")
    assert reg.lifecycle_stage == StrategyLifecycle.ACTIVE.value
    db.close()


def test_disabled_returns_empty() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=-1.0)
    settings = Settings(auto_suspend_enabled=False, auto_suspend_min_trades=25)
    service = SetupAutoSuspendService(settings)
    assert service.evaluate(db) == []
    db.close()


def test_manual_reenable_works() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=-1.0)
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    service = SetupAutoSuspendService(settings, governance=gov)
    service.evaluate(db)
    # manual re-enable path: suspended -> validation -> ... but at least transition allowed? SUSPENDED -> VALIDATION allowed.
    gov.transition(db, strategy_id="trend-following", target=StrategyLifecycle.VALIDATION, reason="manual review")
    reg = db.get(StrategyRegistry, "trend-following")
    assert reg.lifecycle_stage == StrategyLifecycle.VALIDATION.value
    db.close()


def test_tenant_scope_filters_counts() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=-1.0, tenant_id="tenant-a")
    _add_closed(db, count=5, pnl=-1.0, tenant_id="tenant-b")
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    service = SetupAutoSuspendService(settings, governance=gov)
    # tenant-b has only 5, so no action for tenant-b
    actions_b = service.evaluate(db, tenant_id="tenant-b")
    assert actions_b == []
    # tenant-a has 25, suspend
    actions_a = service.evaluate(db, tenant_id="tenant-a")
    assert len(actions_a) == 1
    db.close()


def test_audit_callback_receives_no_secrets() -> None:
    db = build_session()
    _ensure_registry(db)
    _add_closed(db, count=25, pnl=-1.0)
    settings = Settings(auto_suspend_enabled=True, auto_suspend_min_trades=25)
    gov = StrategyGovernanceService(settings)
    captured = {}

    def audit(tenant_id, strategy_id, details):
        captured["tenant_id"] = tenant_id
        captured["strategy_id"] = strategy_id
        captured["details"] = details

    service = SetupAutoSuspendService(settings, governance=gov, audit=audit)
    service.evaluate(db)
    assert captured["strategy_id"] == "trend-following"
    # ensure no secret-like fields
    text = str(captured)
    assert "password" not in text.lower()
    db.close()
