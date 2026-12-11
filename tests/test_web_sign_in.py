"""The web sign-in route works, and a signed-in user can open every workspace.

The route used to call ``AuthRateLimiter.check``, which does not exist, so it
returned HTTP 500. No test signed in, so the suite stayed green. This test is
the acceptance test for the primary path: sign in, then load each page.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base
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
