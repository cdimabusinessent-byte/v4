"""Paper ledger core (TODO item 19)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, StrategyConfig, Tenant, Trade
from app.services import paper_ledger as paper_module
from app.services.paper_ledger import (
    PAPER_DISCLAIMER,
    PaperLedgerError,
    PaperLedgerService,
)
from app.services.tenancy import TenantScope


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _tenant(db, tenant_id: str) -> Tenant:
    tenant = Tenant(id=tenant_id, name=tenant_id, status="ACTIVE")
    db.add(tenant)
    db.commit()
    return tenant


def _config(db, tenant_id: str, name: str, track: str = "user_paper", status: str = "active") -> StrategyConfig:
    row = StrategyConfig(
        tenant_id=tenant_id, name=name, track=track, status=status, strategy_names='["breakout"]'
    )
    db.add(row)
    db.commit()
    return row


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _trade(db, tenant_id: str, *, strategy_config_id: int | None, is_dry_run: bool = True) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol="EURUSD",
        side="BUY",
        quantity=0.1,
        price=1.1,
        quote_amount=11.0,
        rsi_value=50.0,
        signal="BUY",
        status="FILLED",
        is_dry_run=is_dry_run,
        strategy_config_id=strategy_config_id,
    )
    db.add(trade)
    db.commit()
    return trade


def test_create_account_opens_balance_and_deposit_entry(db):
    _tenant(db, "paper-a")
    config = _config(db, "paper-a", "My RSI")
    service = PaperLedgerService()

    account = service.create_account(db, _scope("paper-a"), strategy_config_id=config.id, initial_balance=5000.0)

    assert account["balance"] == 5000.0
    assert account["equity"] == 5000.0
    assert account["strategy_config_id"] == config.id
    assert account["simulated"] is True
    assert account["disclaimer"] == PAPER_DISCLAIMER
    entries = service.list_entries(db, _scope("paper-a"), account["id"])
    assert len(entries) == 1
    assert entries[0]["kind"] == "DEPOSIT"
    assert entries[0]["amount"] == 5000.0
    assert entries[0]["balance_after"] == 5000.0

    # One paper account per strategy config.
    with pytest.raises(PaperLedgerError):
        service.create_account(db, _scope("paper-a"), strategy_config_id=config.id)


def test_beacon_default_config_cannot_use_paper_ledger(db):
    _tenant(db, "paper-b")
    config = _config(db, "paper-b", "Beacon default", track="beacon_default")
    service = PaperLedgerService()

    with pytest.raises(PaperLedgerError, match="user paper strategy configs only"):
        service.create_account(db, _scope("paper-b"), strategy_config_id=config.id)


def test_missing_or_foreign_config_is_rejected(db):
    _tenant(db, "paper-c")
    _tenant(db, "paper-other")
    foreign = _config(db, "paper-other", "Someone else's config")
    service = PaperLedgerService()

    with pytest.raises(PaperLedgerError, match="not found"):
        service.create_account(db, _scope("paper-c"), strategy_config_id=foreign.id)
    with pytest.raises(PaperLedgerError, match="not found"):
        service.create_account(db, _scope("paper-c"), strategy_config_id=9999)


def test_two_paper_configs_keep_separate_balances_and_results(db):
    _tenant(db, "paper-d")
    rsi = _config(db, "paper-d", "My RSI")
    # Only one active user paper config per tenant; the second saved config
    # stays inactive. Its paper account still exists and books its own trades.
    breakout = _config(db, "paper-d", "My breakout", status="inactive")
    service = PaperLedgerService()
    scope = _scope("paper-d")

    rsi_account = service.create_account(db, scope, strategy_config_id=rsi.id, initial_balance=10000.0)
    breakout_account = service.create_account(db, scope, strategy_config_id=breakout.id, initial_balance=2000.0)

    rsi_trade = _trade(db, "paper-d", strategy_config_id=rsi.id)
    breakout_trade = _trade(db, "paper-d", strategy_config_id=breakout.id)

    service.record_trade_result(
        db, scope, rsi_account["id"], realized_pnl=250.0, commission=5.0, swap=-1.0, trade_id=rsi_trade.id
    )
    service.record_trade_result(
        db, scope, breakout_account["id"], realized_pnl=-80.0, commission=2.0, trade_id=breakout_trade.id
    )

    rsi_after = service.get_account(db, scope, rsi_account["id"])
    breakout_after = service.get_account(db, scope, breakout_account["id"])
    assert rsi_after.balance == pytest.approx(10244.0)
    assert rsi_after.equity == pytest.approx(10244.0)
    assert breakout_after.balance == pytest.approx(1918.0)
    assert breakout_after.equity == pytest.approx(1918.0)

    rsi_entries = service.list_entries(db, scope, rsi_account["id"])
    assert [entry["kind"] for entry in rsi_entries] == ["DEPOSIT", "REALIZED_PNL", "COMMISSION", "SWAP"]
    assert rsi_entries[-1]["balance_after"] == pytest.approx(10244.0)
    breakout_entries = service.list_entries(db, scope, breakout_account["id"])
    assert [entry["kind"] for entry in breakout_entries] == ["DEPOSIT", "REALIZED_PNL", "COMMISSION"]

    # Every account ledger adds up to its balance.
    for account in (rsi_after, breakout_after):
        entries = service.list_entries(db, scope, account.id)
        assert sum(entry["amount"] for entry in entries) == pytest.approx(account.balance)


def test_paper_ledger_refuses_live_trade_and_trade_from_other_config(db):
    _tenant(db, "paper-e")
    first = _config(db, "paper-e", "First")
    second = _config(db, "paper-e", "Second", status="inactive")
    service = PaperLedgerService()
    scope = _scope("paper-e")
    account = service.create_account(db, scope, strategy_config_id=first.id)

    live_trade = _trade(db, "paper-e", strategy_config_id=first.id, is_dry_run=False)
    with pytest.raises(PaperLedgerError, match="paper trades only"):
        service.record_trade_result(db, scope, account["id"], realized_pnl=10.0, trade_id=live_trade.id)

    other_trade = _trade(db, "paper-e", strategy_config_id=second.id)
    with pytest.raises(PaperLedgerError, match="another strategy config"):
        service.record_trade_result(db, scope, account["id"], realized_pnl=10.0, trade_id=other_trade.id)

    # Nothing was posted by the refused calls.
    assert service.get_account(db, scope, account["id"]).balance == 10000.0


def test_paper_ledger_is_tenant_scoped(db):
    _tenant(db, "paper-f")
    _tenant(db, "paper-g")
    config = _config(db, "paper-f", "Mine")
    service = PaperLedgerService()
    account = service.create_account(db, _scope("paper-f"), strategy_config_id=config.id)

    assert service.list_accounts(db, _scope("paper-g")) == []
    with pytest.raises(PaperLedgerError):
        service.get_account(db, _scope("paper-g"), account["id"])
    with pytest.raises(PaperLedgerError):
        service.post_entry(db, _scope("paper-g"), account["id"], kind="ADJUSTMENT", amount=1.0)


def test_entry_validation_and_withdrawal_guard(db):
    _tenant(db, "paper-h")
    config = _config(db, "paper-h", "Guarded")
    service = PaperLedgerService()
    scope = _scope("paper-h")
    account = service.create_account(db, scope, strategy_config_id=config.id, initial_balance=100.0)

    with pytest.raises(PaperLedgerError):
        service.post_entry(db, scope, account["id"], kind="BOGUS", amount=1.0)
    with pytest.raises(PaperLedgerError):
        service.post_entry(db, scope, account["id"], kind="DEPOSIT", amount=-5.0)
    with pytest.raises(PaperLedgerError):
        service.post_entry(db, scope, account["id"], kind="WITHDRAWAL", amount=-500.0)
    with pytest.raises(PaperLedgerError):
        service.post_entry(db, scope, account["id"], kind="ADJUSTMENT", amount=0.0)

    service.post_entry(db, scope, account["id"], kind="WITHDRAWAL", amount=-40.0)
    updated = service.get_account(db, scope, account["id"])
    assert updated.balance == pytest.approx(60.0)
    assert updated.equity == pytest.approx(60.0)


def test_paper_ledger_never_calls_a_broker_client(monkeypatch):
    """The paper ledger module has no broker path, and its calls reach no MT5 client."""
    source = Path(paper_module.__file__).read_text(encoding="utf-8")
    assert "Mt5TradingClient" not in source
    assert "import mt5" not in source
    assert "from app.services.mt5" not in source

    from app.services import mt5 as mt5_module

    def _fail(*args, **kwargs):
        raise AssertionError("The paper ledger must not call the broker client.")

    for name in ("initialize", "login", "order_send", "positions_get", "shutdown"):
        if hasattr(mt5_module.Mt5TradingClient, name):
            monkeypatch.setattr(mt5_module.Mt5TradingClient, name, _fail)
    monkeypatch.setattr(mt5_module, "mt5", None)

    engine = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        _tenant(db, "paper-i")
        config = _config(db, "paper-i", "No broker")
        service = PaperLedgerService()
        scope = _scope("paper-i")
        account = service.create_account(db, scope, strategy_config_id=config.id)
        trade = _trade(db, "paper-i", strategy_config_id=config.id)
        result = service.record_trade_result(
            db, scope, account["id"], realized_pnl=15.0, commission=1.0, trade_id=trade.id
        )
        assert result["account"]["balance"] == pytest.approx(10014.0)
    finally:
        db.close()
        engine.dispose()


def test_reset_account_restores_balance_and_replaces_entries(db):
    _tenant(db, "paper-reset")
    config = _config(db, "paper-reset", "Reset me")
    service = PaperLedgerService()
    scope = _scope("paper-reset")
    account = service.create_account(db, scope, strategy_config_id=config.id, initial_balance=1000.0)
    service.post_entry(db, scope, account["id"], kind="ADJUSTMENT", amount=50.0, note="boost")
    assert service.get_account(db, scope, account["id"]).balance == pytest.approx(1050.0)

    reset = service.reset_account(db, scope, account["id"], initial_balance=2000.0)
    assert reset["balance"] == 2000.0
    assert reset["initial_balance"] == 2000.0
    entries = service.list_entries(db, scope, account["id"])
    assert len(entries) == 1
    assert entries[0]["kind"] == "DEPOSIT"
    assert entries[0]["amount"] == 2000.0
