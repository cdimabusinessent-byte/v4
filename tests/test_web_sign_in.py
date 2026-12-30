"""The web sign-in route works, and a signed-in user can open every workspace.

The route used to call ``AuthRateLimiter.check``, which does not exist, so it
returned HTTP 500. No test signed in, so the suite stayed green. This test is
the acceptance test for the primary path: sign in, then load each page.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base, ExecutionCostProfile, StrategyRegistry, TenantMembership
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery-staple"
WORKSPACES = (
    "/",
    "/ui/market-intelligence",
    "/ui/strategies",
    "/ui/portfolio-risk",
    "/ui/positions-execution",
    "/ui/research-lab",
    "/ui/operations",
    "/ui/administration",
)


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def test_web_sign_in_loads_every_workspace() -> None:
    db, _ = _database()
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=EMAIL,
            password=PASSWORD,
            display_name="owner",
            device_name="test",
        ),
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth

        wrong_password = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": "wrong-password", "device_name": "Beacon Web"},
        )
        assert wrong_password.status_code == 401, wrong_password.text

        signed_in = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text
        assert signed_in.json()["csrf_token"]
        assert client.cookies.get(app.state.settings.saas_cookie_name)

        for path in WORKSPACES:
            page = client.get(path)
            assert page.status_code == 200, f"{path} returned {page.status_code}: {page.text[:300]}"
            assert "<html" in page.text.lower(), f"{path} did not return a page"
    db.close()


def test_signed_in_user_can_open_strategy_list_and_detail() -> None:
    """The strategy pages must stay reachable for a normal tenant member."""
    db, _ = _database()
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
    db.add(
        StrategyRegistry(
            strategy_id="trend-following",
            display_name="Trend Following",
            hypothesis="Trends persist across sessions.",
            supported_timeframes='["1h"]',
            suitable_regimes='["trend"]',
            lifecycle_stage="RESEARCH",
            enabled_for_signals=False,
            status_reason="Registered for the route test.",
        )
    )
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        signed_in = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text

        listed = client.get("/ui/strategies")
        assert listed.status_code == 200, listed.text[:300]
        assert "Trend Following" in listed.text
        assert "/ui/strategies/trend-following" in listed.text

        detail = client.get("/ui/strategies/trend-following")
        assert detail.status_code == 200, detail.text[:300]
        assert "Trend Following" in detail.text
        assert "INSUFFICIENT EVIDENCE" in detail.text
    db.close()


def test_mobile_shell_has_five_tabs_and_a_more_sheet() -> None:
    """The phone shell keeps four primary tabs plus a More sheet for the rest."""
    db, _ = _database()
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        signed_in = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text
        page = client.get("/ui/strategies")
        assert page.status_code == 200, page.text[:300]

    tabs = page.text.split('class="tabbar"', 1)[1].split("</nav>", 1)[0]
    assert tabs.count('class="tab"') == 5
    assert 'id="more-tab"' in tabs
    assert 'aria-controls="more-sheet"' in tabs
    for label in ("Home", "Markets", "Signals", "Positions", "More"):
        assert f"<span>{label}</span>" in tabs
    assert 'href="/ui/signal-dashboard"' in tabs
    more_button = page.text.split('id="more-tab"', 1)[1].split("</button>", 1)[0]
    assert 'aria-current="page"' in more_button

    assert page.text.count("class=\"more-link\"") == 10
    for href in ("/ui/portfolio-risk", "/ui/strategies", "/ui/paper-ledger", "/ui/companion", "/ui/research-lab", "/ui/operations", "/ui/administration"):
        assert f'href="{href}"' in page.text
    assert 'aria-modal="true"' in page.text
    assert "/static/js/mobile-nav.js" in page.text

    # The desktop rail still lists every workspace (grouped navigation).
    rail = page.text.split('class="nav-rail"', 1)[1].split("</aside>", 1)[0]
    assert rail.count('class="nav-link"') == 15
    for href in ("/ui/signal-dashboard", "/ui/trading-settings", "/ui/companion", "/ui/alerts"):
        assert f'href="{href}"' in rail
    db.close()


def _cost_profile(tenant_id: str, symbol: str) -> ExecutionCostProfile:
    now = datetime.now(UTC)
    return ExecutionCostProfile(
        tenant_id=tenant_id,
        provider="mt5",
        execution_symbol=symbol,
        session_label="ALL",
        sample_size=5,
        median_spread_bps=1.0,
        median_slippage_bps=0.2,
        median_fee_bps=0.0,
        observed_from=now,
        observed_to=now,
    )


def test_research_lab_shows_only_the_signed_in_tenant() -> None:
    db, _ = _database()
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
    membership = db.scalar(select(TenantMembership))
    assert membership is not None
    db.add_all(
        [
            _cost_profile(membership.tenant_id, "OWNPAIR"),
            _cost_profile("other-tenant", "OTHERPAIR"),
        ]
    )
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        signed_in = client.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text

        listed = client.get("/api/research/execution-cost-profiles")
        assert listed.status_code == 200, listed.text
        assert [row["execution_symbol"] for row in listed.json()] == ["OWNPAIR"]

        page = client.get("/ui/research-lab")
        assert page.status_code == 200, page.text[:300]
        assert "OWNPAIR" in page.text
        assert "OTHERPAIR" not in page.text
    db.close()
