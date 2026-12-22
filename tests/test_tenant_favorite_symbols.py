from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService


PASSWORD = "correct-horse-battery-staple"


def database() -> tuple[Session, sessionmaker]:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(auth: MobileAuthService, db: Session, email: str) -> str:
    auth.register_user(db, MobileAuthRegisterRequest(email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"))
    from app.models import AppUser
    from sqlalchemy import select

    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def bearer_token(auth: MobileAuthService, db: Session, email: str) -> str:
    result = auth.login_user(db, MobileAuthLoginRequest(email=email, password=PASSWORD, device_name="test"))
    return result["session"]["token"]


def test_favorite_symbols_get_and_post() -> None:
    db, _ = database()
    auth = MobileAuthService()
    register(auth, db, "favorites@example.com")
    token = bearer_token(auth, db, "favorites@example.com")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/tenant/favorite-symbols", headers=headers).json()["symbols"] == []

        response = client.post(
            "/api/tenant/favorite-symbols",
            headers=headers,
            json={"symbols": ["EURUSD", "GBPUSD", "EURUSD"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["symbols"] == ["EURUSD", "GBPUSD"]

        assert client.get("/api/tenant/favorite-symbols", headers=headers).json()["symbols"] == ["EURUSD", "GBPUSD"]
    db.close()


def test_favorite_symbols_are_tenant_isolated() -> None:
    db, _ = database()
    auth = MobileAuthService()
    register(auth, db, "alice-fav@example.com")
    register(auth, db, "bob-fav@example.com")
    alice_token = bearer_token(auth, db, "alice-fav@example.com")
    bob_token = bearer_token(auth, db, "bob-fav@example.com")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        alice_headers = {"Authorization": f"Bearer {alice_token}"}
        bob_headers = {"Authorization": f"Bearer {bob_token}"}

        client.post("/api/tenant/favorite-symbols", headers=alice_headers, json={"symbols": ["EURUSD"]})
        client.post("/api/tenant/favorite-symbols", headers=bob_headers, json={"symbols": ["GBPUSD"]})

        assert client.get("/api/tenant/favorite-symbols", headers=alice_headers).json()["symbols"] == ["EURUSD"]
        assert client.get("/api/tenant/favorite-symbols", headers=bob_headers).json()["symbols"] == ["GBPUSD"]
    db.close()


def test_favorite_symbols_post_requires_csrf_for_cookie_session() -> None:
    db, _ = database()
    auth = MobileAuthService()
    auth.register_user(db, MobileAuthRegisterRequest(email="csrf-fav@example.com", password=PASSWORD, display_name="csrf", device_name="test"))

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        signed_in = client.post("/api/auth/login", json={"email": "csrf-fav@example.com", "password": PASSWORD, "device_name": "Beacon Web"})
        assert signed_in.status_code == 200, signed_in.text
        csrf = signed_in.json()["csrf_token"]

        refused = client.post("/api/tenant/favorite-symbols", json={"symbols": ["EURUSD"]})
        assert refused.status_code == 403
        assert refused.json()["detail"] == "CSRF validation failed."

        allowed = client.post("/api/tenant/favorite-symbols", json={"symbols": ["EURUSD"]}, headers={"X-CSRF-Token": csrf})
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["symbols"] == ["EURUSD"]
    db.close()
