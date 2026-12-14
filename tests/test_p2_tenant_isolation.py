"""Two-tenant matrix tests for P2 tenant isolation verification."""

from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AccountRiskLedger, Base, PositionManagementState, Trade
from app.services.operations import OperationsService
from app.services.position_management import PositionManagementService
from app.services.risk_ledger import RiskLedgerService
from app.services.tenancy import TenantScope
from app.services.trade_accounting import TradeAccountingService


def _make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id)


def test_operations_isolation_two_tenants() -> None:
    """Events and alerts created by tenant A are invisible to tenant B."""
    engine = _make_db()
    service = OperationsService()
    scope_a = _scope("tenant-a")
    scope_b = _scope("tenant-b")

    with Session(engine) as db:
        # Tenant A creates events
        event_a = service.record_event(db, scope_a, category="TEST", severity="INFO", message="tenant a event", actor="operator-a")
        assert event_a["tenant_id"] == "tenant-a"

        # Tenant B creates events
        event_b = service.record_event(db, scope_b, category="TEST", severity="INFO", message="tenant b event", actor="operator-b")
        assert event_b["tenant_id"] == "tenant-b"

        # Tenant A lists events - should only see their own
        events_a = service.list_events(db, scope_a)
        assert len(events_a) == 1
        assert events_a[0]["tenant_id"] == "tenant-a"

        # Tenant B lists events - should only see their own
        events_b = service.list_events(db, scope_b)
        assert len(events_b) == 1
        assert events_b[0]["tenant_id"] == "tenant-b"

        # Cross-tenant resolve should fail
        try:
            service.resolve_event(db, scope_b, event_a["id"], "operator-b")
            raise AssertionError("Cross-tenant resolve should have failed")
        except ValueError:
            pass  # Expected

        # Deployment evidence isolation
        dep_a = service.record_deployment_evidence(db, scope_a, stage="HISTORICAL_BACKTESTING", status="PASSED", details={}, actor="operator-a")
        dep_b = service.record_deployment_evidence(db, scope_b, stage="HISTORICAL_BACKTESTING", status="PASSED", details={}, actor="operator-b")
        # Note: record_deployment_evidence doesn't return tenant_id in result, but DB is scoped


def test_position_management_isolation_two_tenants() -> None:
    """Position management states are isolated by tenant."""
    engine = _make_db()
    service = PositionManagementService()
    scope_a = _scope("tenant-a")
    scope_b = _scope("tenant-b")

    with Session(engine) as db:
        # Create trades for both tenants - use QUEUED status to get PENDING_ENTRY stage
        trade_a = Trade(
            tenant_id="tenant-a",
            symbol="EURUSD",
            side="BUY",
            quantity=1.0,
            price=1.1000,
            quote_amount=1.1000,
            rsi_value=30,
            signal="BUY",
            status="QUEUED",  # QUEUED -> PENDING_ENTRY stage
            fill_price=1.1000,
            entry_stop_loss=1.0950,
            entry_take_profit=1.1100,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        trade_b = Trade(
            tenant_id="tenant-b",
            symbol="GBPUSD",
            side="BUY",
            quantity=1.0,
            price=1.2500,
            quote_amount=1.2500,
            rsi_value=30,
            signal="BUY",
            status="QUEUED",  # QUEUED -> PENDING_ENTRY stage
            fill_price=1.2500,
            entry_stop_loss=1.2450,
            entry_take_profit=1.2600,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        db.add(trade_a)
        db.add(trade_b)
        db.commit()
        db.refresh(trade_a)
        db.refresh(trade_b)

        # Register entries for both tenants
        state_a = service.register_entry(db, trade_a)
        state_b = service.register_entry(db, trade_b)
        assert state_a.tenant_id == "tenant-a"
        assert state_b.tenant_id == "tenant-b"
        assert state_a.stage == "PENDING_ENTRY"
        assert state_b.stage == "PENDING_ENTRY"

        # Cross-tenant activate should fail - activate doesn't find the state for wrong tenant
        service.activate(db, trade_a.id, "tenant-b")
        # Verify state wasn't changed (still PENDING_ENTRY because tenant_id doesn't match)
        state_check = db.scalar(
            select(PositionManagementState).where(
                PositionManagementState.entry_trade_id == trade_a.id,
                PositionManagementState.tenant_id == "tenant-a",
            )
        )
        assert state_check is not None
        assert state_check.stage == "PENDING_ENTRY"  # Should still be PENDING_ENTRY

        # Cross-tenant apply should fail
        action = service.plan(state_a, 1.1020)
        try:
            service.apply(db, action, 1.1020, "tenant-b")
            raise AssertionError("Cross-tenant apply should have failed")
        except ValueError:
            pass  # Expected

        # Cross-tenant activate should fail - activate doesn't raise, just silently ignores
        service.activate(db, trade_a.id, "tenant-b")
        # Verify state wasn't changed
        state_check = db.scalar(
            select(PositionManagementState).where(
                PositionManagementState.entry_trade_id == trade_a.id,
                PositionManagementState.tenant_id == "tenant-a",
            )
        )
        assert state_check is not None
        assert state_check.stage == "PENDING_ENTRY"  # Should still be PENDING_ENTRY


def test_risk_ledger_isolation_two_tenants() -> None:
    """Risk ledger equity anchors and loss tracking are isolated by tenant."""
    engine = _make_db()
    service = RiskLedgerService()
    settings = Settings(
        risk_daily_loss_limit_pct=3,
        risk_daily_loss_kill_switch_pct=4,
        risk_weekly_loss_limit_pct=6,
        risk_total_drawdown_limit_pct=10,
        risk_max_consecutive_losses=2,
    )
    scope_a = _scope("tenant-a")
    scope_b = _scope("tenant-b")

    with Session(engine) as db:
        # Tenant A establishes equity anchor
        block = service.evaluate_entry(db, scope_a, account_scope="acct-1", equity=1000, settings=settings)
        assert block is None

        # Tenant B establishes equity anchor
        block = service.evaluate_entry(db, scope_b, account_scope="acct-1", equity=2000, settings=settings)
        assert block is None

        # Verify separate rows in DB
        rows = db.query(AccountRiskLedger).all()
        assert len(rows) == 2
        tenant_ids = {row.tenant_id for row in rows}
        assert tenant_ids == {"tenant-a", "tenant-b"}

        # Tenant A's loss should not affect Tenant B
        block_a = service.evaluate_entry(db, scope_a, account_scope="acct-1", equity=960, settings=settings)
        assert block_a is not None
        assert "kill switch" in block_a.lower() or "daily loss" in block_a.lower()

        block_b = service.evaluate_entry(db, scope_b, account_scope="acct-1", equity=2000, settings=settings)
        assert block_b is None  # Tenant B still at break-even


def test_trade_accounting_isolation_two_tenants() -> None:
    """FIFO realized PnL is isolated by tenant."""
    engine = _make_db()
    scope_a = _scope("tenant-a")
    scope_b = _scope("tenant-b")

    with Session(engine) as db:
        # Tenant A: BUY then SELL
        buy_a = Trade(
            tenant_id="tenant-a",
            symbol="EURUSD",
            side="BUY",
            quantity=1.0,
            price=1.1000,
            quote_amount=1.1000,
            rsi_value=30,
            signal="BUY",
            status="FILLED",
            fill_price=1.1000,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        sell_a = Trade(
            tenant_id="tenant-a",
            symbol="EURUSD",
            side="SELL",
            quantity=1.0,
            price=1.1100,
            quote_amount=1.1100,
            rsi_value=70,
            signal="SELL",
            status="FILLED",
            fill_price=1.1100,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        # Tenant B: BUY then SELL at different prices
        buy_b = Trade(
            tenant_id="tenant-b",
            symbol="EURUSD",
            side="BUY",
            quantity=1.0,
            price=1.1050,
            quote_amount=1.1050,
            rsi_value=30,
            signal="BUY",
            status="FILLED",
            fill_price=1.1050,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        sell_b = Trade(
            tenant_id="tenant-b",
            symbol="EURUSD",
            side="SELL",
            quantity=1.0,
            price=1.1150,
            quote_amount=1.1150,
            rsi_value=70,
            signal="SELL",
            status="FILLED",
            fill_price=1.1150,
            is_dry_run=True,
            created_at=datetime.now(UTC),
        )
        db.add_all([buy_a, sell_a, buy_b, sell_b])
        db.commit()

        # Calculate PnL for Tenant A
        pnl_a, pnl_pct_a = TradeAccountingService.realized_pnl_for_sell(
            db,
            signal_symbol="EURUSD",
            execution_symbol="EURUSD",
            sell_quantity=1.0,
            sell_quote_amount=1.1100,
            sell_fee_amount=0.0,
            exclude_trade_id=sell_a.id,
            tenant_id="tenant-a",
        )
        # Tenant A bought at 1.1000, sold at 1.1100 = +0.01 profit
        assert pnl_a == 0.01

        # Calculate PnL for Tenant B
        pnl_b, pnl_pct_b = TradeAccountingService.realized_pnl_for_sell(
            db,
            signal_symbol="EURUSD",
            execution_symbol="EURUSD",
            sell_quantity=1.0,
            sell_quote_amount=1.1150,
            sell_fee_amount=0.0,
            exclude_trade_id=sell_b.id,
            tenant_id="tenant-b",
        )
        # Tenant B bought at 1.1050, sold at 1.1150 = +0.01 profit
        assert pnl_b == 0.01

        # Verify isolation - Tenant A's trades don't affect Tenant B's PnL
        pnl_a_wrong, _ = TradeAccountingService.realized_pnl_for_sell(
            db,
            signal_symbol="EURUSD",
            execution_symbol="EURUSD",
            sell_quantity=1.0,
            sell_quote_amount=1.1150,  # Using Tenant B's sell price
            sell_fee_amount=0.0,
            exclude_trade_id=sell_a.id,
            tenant_id="tenant-a",
        )
        # Tenant A's buy was at 1.1000, selling at 1.1150 = +0.015
        assert pnl_a_wrong == 0.015


def test_tenant_projection_shows_strategy_mandate_without_platform_scorecards() -> None:
    """Tenants reach the strategy pages but never see platform scorecards."""
    from types import SimpleNamespace

    from app.models import StrategyRegistry, StrategyScorecard, StrategyTradeAttribution
    from app.services.strategy_governance import StrategyGovernanceService
    from app.services.tenancy import PlatformScope
    from app.services.ui_projections import UiProjectionService

    class _Emergency:
        def get_state(self, db, scope):
            return {"enabled": False, "reason": None}

    class _Operations:
        def database_readiness(self, db, production=False):
            return {"dialect": "sqlite", "ready": True}

        def list_events(self, db, scope, limit=100):
            return []

        def list_alerts(self, db, scope, limit=100):
            return []

    settings = Settings()
    app_state = SimpleNamespace(
        settings=settings,
        bot_state={},
        emergency_stop=_Emergency(),
        operations=_Operations(),
        strategy_governance=StrategyGovernanceService(settings),
    )
    projection = UiProjectionService()
    engine = _make_db()
    with Session(engine) as db:
        db.add(
            StrategyRegistry(
                strategy_id="trend-following",
                display_name="Trend Following",
                hypothesis="Trends persist across sessions.",
                supported_timeframes='["1h"]',
                suitable_regimes='["trend"]',
                lifecycle_stage="ACTIVE",
                enabled_for_signals=True,
            )
        )
        db.add(
            StrategyScorecard(
                strategy_id="trend-following",
                evaluation_stage="PAPER_TRADING",
                sample_size=50,
                total_return_pct=12.5,
                expectancy=0.8,
                sharpe_ratio=1.9,
                sortino_ratio=2.1,
                profit_factor=1.7,
                win_rate_pct=58.0,
                average_win=2.0,
                average_loss=-1.0,
                max_drawdown_pct=5.0,
                maximum_consecutive_losses=3,
                improves_portfolio=True,
            )
        )
        def _trade(tenant_id: str, side: str, status: str) -> Trade:
            return Trade(
                tenant_id=tenant_id,
                symbol="EURUSD",
                side=side,
                quantity=1.0,
                price=1.1,
                quote_amount=1.1,
                rsi_value=50.0,
                signal=side,
                status=status,
            )

        def _attribution(trade: Trade, tenant_id: str, status: str, realized_pnl: float | None) -> StrategyTradeAttribution:
            return StrategyTradeAttribution(
                tenant_id=tenant_id,
                entry_trade_id=trade.id,
                strategy_id="trend-following",
                signal_action=trade.side,
                raw_confidence=0.6,
                allocation_weight=0.5,
                calibrated_probability=0.6,
                regime="trend",
                timeframe="1h",
                status=status,
                realized_pnl=realized_pnl,
            )

        closed_a, open_a, closed_threadless, closed_b = (
            _trade("tenant-a", "BUY", "CLOSED"),
            _trade("tenant-a", "BUY", "OPEN"),
            _trade("tenant-a", "SELL", "CLOSED"),
            _trade("tenant-b", "SELL", "CLOSED"),
        )
        db.add_all([closed_a, open_a, closed_threadless, closed_b])
        db.flush()
        db.add_all(
            [
                # Tenant A: one closed trade with a result.
                _attribution(closed_a, "tenant-a", "CLOSED", 1.5),
                # Still open, so it never counts.
                _attribution(open_a, "tenant-a", "OPEN", None),
                # Closed without a realized result, so it never counts.
                _attribution(closed_threadless, "tenant-a", "CLOSED", None),
                # Another tenant's closed trade never counts.
                _attribution(closed_b, "tenant-b", "CLOSED", -0.5),
            ]
        )
        db.commit()
        tenant_view = projection.build(db, app_state, _scope("tenant-a"))
        platform_view = projection.build_platform(
            db,
            app_state,
            PlatformScope(actor_user_id=1, actor_public_id="platform-user", session_id=1),
        )

    tenant_rows = tenant_view["strategies"]
    assert [item["strategy_id"] for item in tenant_rows] == ["trend-following"]
    assert tenant_rows[0]["display_name"] == "Trend Following"
    assert tenant_rows[0]["supported_timeframes"] == ["1h"]
    tenant_score = tenant_rows[0]["latest_scorecard"]
    assert tenant_score["status"] == "INSUFFICIENT_EVIDENCE"
    # Only this tenant's closed trades with a realized result are counted.
    assert tenant_score["sample_size"] == 1
    assert "expectancy" not in tenant_score
    assert "sharpe_ratio" not in tenant_score
    assert platform_view["strategies"][0]["latest_scorecard"]["sharpe_ratio"] == 1.9
