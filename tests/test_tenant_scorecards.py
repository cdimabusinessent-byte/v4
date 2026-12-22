"""Per-tenant scorecards per config (TODO item 15, Phase 2).

Proves: one scorecard per config version, paper and live trades never mix,
two configs never mix, a paper scorecard carries the disclaimer, the
minimum closed-trade count gates the evidence flag, and another tenant
cannot read the scorecard.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, StrategyConfig, Tenant, TenantStrategyScorecard, Trade
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.tenancy import TenantScope
from app.services.tenant_scorecards import TenantScorecardError, TenantScorecardService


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


def _tenant(db, tenant_id: str) -> None:
    db.add(Tenant(id=tenant_id, name=tenant_id, status="ACTIVE"))
    db.commit()


def _config(db, tenant_id: str, name: str, track: str, *, version: int = 1, status: str = "active") -> StrategyConfig:
    row = StrategyConfig(
        tenant_id=tenant_id,
        name=name,
        track=track,
        status=status,
        strategy_names='["breakout"]' if track == "user_paper" else '["trend-following"]',
        version=version,
    )
    db.add(row)
    db.commit()
    return row


def _scope(tenant_id: str) -> TenantScope:
    return TenantScope(tenant_id=tenant_id, actor_user_id=1, role="OWNER")


def _sell(
    db,
    tenant_id: str,
    *,
    config_id: int,
    pnl: float,
    pct: float,
    is_dry_run: bool,
    fee: float = 1.0,
    status: str = "SIMULATED",
) -> Trade:
    trade = Trade(
        tenant_id=tenant_id,
        symbol="EURUSD",
        side="SELL",
        quantity=0.1,
        price=1.1,
        quote_amount=100.0,
        rsi_value=50.0,
        signal="SELL",
        status=status,
        is_dry_run=is_dry_run,
        strategy_config_id=config_id,
        realized_pnl=pnl,
        realized_pnl_pct=pct,
        fee_amount=fee,
    )
    db.add(trade)
    db.commit()
    return trade


def _buys(db, tenant_id: str, config_id: int, count: int) -> None:
    for _ in range(count):
        db.add(
            Trade(
                tenant_id=tenant_id,
                symbol="EURUSD",
                side="BUY",
                quantity=0.1,
                price=1.1,
                quote_amount=100.0,
                rsi_value=50.0,
                signal="BUY",
                status="SIMULATED",
                is_dry_run=True,
                strategy_config_id=config_id,
            )
        )
    db.commit()


def test_paper_scorecard_counts_only_paper_trades_of_that_config(db):
    _tenant(db, "sc-a")
    paper = _config(db, "sc-a", "My paper", "user_paper")
    other = _config(db, "sc-a", "Other paper", "user_paper", status="inactive")
    live = _config(db, "sc-a", "Beacon default", "beacon_default")

    _sell(db, "sc-a", config_id=paper.id, pnl=10.0, pct=2.0, is_dry_run=True)
    _sell(db, "sc-a", config_id=paper.id, pnl=-5.0, pct=-1.0, is_dry_run=True)
    # Live trade on the paper config id and paper trade on the other config
    # must never enter this scorecard.
    _sell(db, "sc-a", config_id=paper.id, pnl=999.0, pct=99.0, is_dry_run=False)
    _sell(db, "sc-a", config_id=other.id, pnl=500.0, pct=50.0, is_dry_run=True)
    _sell(db, "sc-a", config_id=live.id, pnl=700.0, pct=70.0, is_dry_run=False)

    service = TenantScorecardService()
    card = service.get_scorecard(db, _scope("sc-a"), paper.id)

    assert card["sample_size"] == 2
    assert card["total_realized_pnl"] == 5.0
    assert card["total_fees"] == 2.0
    assert card["track"] == "user_paper"
    assert card["simulated"] is True
    assert card["disclaimer"] == PAPER_DISCLAIMER
    assert card["has_enough_evidence"] is False  # 2 < 30
    assert card["config_version"] == 1


def test_live_scorecard_counts_only_live_trades(db):
    _tenant(db, "sc-b")
    live = _config(db, "sc-b", "Beacon default", "beacon_default")
    paper = _config(db, "sc-b", "My paper", "user_paper")

    _sell(db, "sc-b", config_id=live.id, pnl=20.0, pct=4.0, is_dry_run=False, status="FILLED")
    _sell(db, "sc-b", config_id=live.id, pnl=900.0, pct=90.0, is_dry_run=True)
    _sell(db, "sc-b", config_id=paper.id, pnl=300.0, pct=30.0, is_dry_run=True)

    card = TenantScorecardService().get_scorecard(db, _scope("sc-b"), live.id)

    assert card["sample_size"] == 1
    assert card["total_realized_pnl"] == 20.0
    assert card["track"] == "beacon_default"
    assert card["simulated"] is False
    assert card["disclaimer"] is None


def test_open_buys_and_unpriced_sells_never_count(db):
    _tenant(db, "sc-c")
    paper = _config(db, "sc-c", "My paper", "user_paper")
    _buys(db, "sc-c", paper.id, 5)
    unpriced = _sell(db, "sc-c", config_id=paper.id, pnl=0.0, pct=0.0, is_dry_run=True)
    unpriced.realized_pnl = None
    db.commit()

    card = TenantScorecardService().get_scorecard(db, _scope("sc-c"), paper.id)

    assert card["sample_size"] == 0
    assert card["total_realized_pnl"] == 0.0


def test_enough_evidence_at_thirty_closed_trades(db):
    _tenant(db, "sc-d")
    paper = _config(db, "sc-d", "My paper", "user_paper")
    for _ in range(30):
        _sell(db, "sc-d", config_id=paper.id, pnl=2.0, pct=1.0, is_dry_run=True)

    card = TenantScorecardService().get_scorecard(db, _scope("sc-d"), paper.id)

    assert card["sample_size"] == 30
    assert card["has_enough_evidence"] is True
    assert card["win_rate_pct"] == 100.0


def test_new_config_version_gets_a_new_scorecard(db):
    _tenant(db, "sc-e")
    paper = _config(db, "sc-e", "My paper", "user_paper", version=1)
    _sell(db, "sc-e", config_id=paper.id, pnl=10.0, pct=2.0, is_dry_run=True)
    service = TenantScorecardService()
    first = service.get_scorecard(db, _scope("sc-e"), paper.id)
    assert first["config_version"] == 1
    assert first["sample_size"] == 1

    # Edit bumps the version. The version 1 row stays for history.
    paper.version = 2
    db.commit()
    second = service.get_scorecard(db, _scope("sc-e"), paper.id)
    assert second["config_version"] == 2
    assert second["id"] != first["id"]

    rows = db.scalars(
        select(TenantStrategyScorecard).where(TenantStrategyScorecard.strategy_config_id == paper.id)
    ).all()
    assert {row.config_version for row in rows} == {1, 2}

    # A second read of version 2 reuses the same saved row.
    again = service.get_scorecard(db, _scope("sc-e"), paper.id)
    assert again["id"] == second["id"]


def test_refresh_rebuilds_from_trades(db):
    _tenant(db, "sc-f")
    paper = _config(db, "sc-f", "My paper", "user_paper")
    _sell(db, "sc-f", config_id=paper.id, pnl=10.0, pct=2.0, is_dry_run=True)
    service = TenantScorecardService()
    service.get_scorecard(db, _scope("sc-f"), paper.id)

    _sell(db, "sc-f", config_id=paper.id, pnl=-10.0, pct=-2.0, is_dry_run=True)
    rebuilt = service.refresh_scorecard(db, _scope("sc-f"), paper.id)

    assert rebuilt["sample_size"] == 2
    assert rebuilt["total_realized_pnl"] == 0.0


def test_other_tenant_cannot_read(db):
    _tenant(db, "sc-g")
    _tenant(db, "sc-h")
    paper = _config(db, "sc-g", "My paper", "user_paper")

    with pytest.raises(TenantScorecardError):
        TenantScorecardService().get_scorecard(db, _scope("sc-h"), paper.id)


def test_list_scorecards_covers_both_tracks(db):
    _tenant(db, "sc-i")
    _config(db, "sc-i", "Beacon default", "beacon_default")
    _config(db, "sc-i", "My paper", "user_paper")

    cards = TenantScorecardService().list_scorecards(db, _scope("sc-i"))

    assert {card["track"] for card in cards} == {"beacon_default", "user_paper"}
    paper_card = next(card for card in cards if card["track"] == "user_paper")
    assert paper_card["disclaimer"] == PAPER_DISCLAIMER


def test_scorecard_api_routes(db):
    """GET list, GET one, POST refresh over HTTP with a real principal."""
    from fastapi import Request
    from fastapi.testclient import TestClient

    from app.api.dependencies import require_csrf, require_current_principal
    from app.config import get_settings
    from app.database import get_db
    from app.main import app as shared_app
    from app.services.tenancy import CurrentPrincipal, TenantScope

    _tenant(db, "sc-api")
    paper = _config(db, "sc-api", "API paper", "user_paper")
    _sell(db, "sc-api", config_id=paper.id, pnl=12.0, pct=3.0, is_dry_run=True)

    def override_db():
        yield db

    principal = CurrentPrincipal(
        user_id=1,
        user_public_id="sc-api-user",
        tenant_id="sc-api",
        role="OWNER",
        session_id=1,
        email="api@example.com",
        display_name="API",
    )

    def override_principal():
        return principal

    from app.services.tenant_scorecards import TenantScorecardService as _Svc
    shared_app.state.tenant_scorecard_service = _Svc()
    shared_app.state.settings = get_settings()
    shared_app.dependency_overrides[get_db] = override_db
    shared_app.dependency_overrides[require_current_principal] = override_principal
    shared_app.dependency_overrides[require_csrf] = override_principal
    try:
        client = TestClient(shared_app)
        listed = client.get("/api/strategy-configs/scorecards")
        assert listed.status_code == 200, listed.text
        cards = listed.json()["scorecards"]
        assert len(cards) == 1
        assert cards[0]["sample_size"] == 1

        one = client.get(f"/api/strategy-configs/{paper.id}/scorecard")
        assert one.status_code == 200, one.text
        assert one.json()["scorecard"]["disclaimer"] == "Simulated results. Not real trading results."

        refreshed = client.post(f"/api/strategy-configs/{paper.id}/scorecard/refresh")
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["scorecard"]["sample_size"] == 1
    finally:
        shared_app.dependency_overrides.pop(get_db, None)
        shared_app.dependency_overrides.pop(require_current_principal, None)
        shared_app.dependency_overrides.pop(require_csrf, None)
