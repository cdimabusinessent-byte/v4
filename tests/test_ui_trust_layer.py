"""UI-1: trust layer — freshness chips, evidence badges, no-store, helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dashboard import _fmt_duration, _fmt_percent, _fmt_price
from app.main import create_app, get_db
from app.models import Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def register_and_login(db: Session) -> dict[str, str]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="owner@example.com", password=PASSWORD, display_name="owner", device_name="test"
        ),
    )
    result = auth.login_user(
        db, MobileAuthLoginRequest(email="owner@example.com", password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def test_number_helpers_never_invent_zero():
    assert _fmt_price(None) == "—"
    assert _fmt_price("not-a-number") == "—"
    assert _fmt_price(1.234567) == "1.23457"
    assert _fmt_price(12345.6) == "12,345.60"
    assert _fmt_percent(None) == "—"
    assert _fmt_percent(12.34) == "12.3%"
    assert _fmt_duration(None) == "—"
    assert _fmt_duration(5) == "5s"
    assert _fmt_duration(65) == "1m 05s"
    assert _fmt_duration(3725) == "1h 2m"


def test_freshness_chip_and_evidence_badge_on_pages():
    db, _ = make_db()
    headers = register_and_login(db)
    client = make_client(db)

    for path, needle in [
        ("/", "freshness-chip"),
        ("/ui/portfolio-risk", "freshness-chip"),
        ("/ui/operations", "freshness-chip"),
        ("/ui/market-intelligence", "freshness-chip"),
    ]:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text[:400])
        assert needle in response.text, path

    # Evidence statuses render as neutral badges with the status word.
    risk_page = client.get("/ui/portfolio-risk", headers=headers).text
    assert "badge--insufficient" in risk_page
    assert "Insufficient evidence" in risk_page

    # The healthy status is a neutral evidence badge, not a green light.
    home = client.get("/", headers=headers).text
    assert "badge--evidence" in home

    # The chip carries the server as_of value and no client-made number.
    assert "As of" in home
    assert "data-freshness-chip" in home


def test_direction_is_neutral_and_missing_values_are_dashes():
    db, _ = make_db()
    headers = register_and_login(db)
    client = make_client(db)

    market = client.get("/ui/market-intelligence", headers=headers)
    assert market.status_code == 200
    # BUY green / SELL red is gone.
    assert "badge--healthy" not in market.text or "BUY" not in market.text
    assert "badge--direction" in client.get("/static/css/components.css").text

    # Empty states now carry the reason plus a next step.
    home = client.get("/", headers=headers).text
    assert "empty-state--insufficient" in home
    assert "empty-state__step" in home or "empty-state__message" in home


def test_no_store_on_dynamic_responses_only():
    db, _ = make_db()
    headers = register_and_login(db)
    client = make_client(db)

    page = client.get("/", headers=headers)
    assert page.headers.get("cache-control") == "no-store"

    summary = client.get("/api/ui/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.headers.get("cache-control") == "no-store"

    health = client.get("/health")
    assert health.headers.get("cache-control") != "no-store"

    static = client.get("/static/css/components.css")
    assert static.headers.get("cache-control") != "no-store"


def test_stale_chip_is_marked_stale():
    """A projection older than 60s gets the amber stale marker."""
    from app.api.dashboard import templates

    template = templates.env.from_string(
        '{% from "macros.html" import freshness_chip %}{{ freshness_chip(s) }}'
    )
    old = {
        "as_of": (datetime.now(UTC) - timedelta(minutes=4)).isoformat(),
        "freshness_seconds": 240,
    }
    rendered = template.render(s=old)
    assert "freshness-chip--stale" in rendered
    assert "4m 00s old" in rendered

    fresh = {"as_of": datetime.now(UTC).isoformat(), "freshness_seconds": 5}
    rendered_fresh = template.render(s=fresh)
    assert "freshness-chip--stale" not in rendered_fresh
    assert "5s old" in rendered_fresh
