"""Web push: opt-in key, subscription storage, generic queue and revocation."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base, PushSubscription
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery-staple"
ENDPOINT = "https://127.0.0.1:9/push/device-1"


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _signed_in_client(db: Session):
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(email=EMAIL, password=PASSWORD, display_name="owner", device_name="test"),
    )
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    app.state.mobile_auth_service = auth
    signed_in = client.post(
        "/api/auth/login",
        json={"email": EMAIL, "password": PASSWORD, "device_name": "Beacon Web"},
    )
    assert signed_in.status_code == 200, signed_in.text
    return client, signed_in.json()["csrf_token"], app


def test_push_key_needs_a_session_and_returns_a_public_key() -> None:
    db, _ = _database()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/push/key").status_code == 401
        assert anonymous.get("/api/push/pending").status_code == 401

    client, _token, _app = _signed_in_client(db)
    try:
        response = client.get("/api/push/key")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["enabled"] is True
        # An uncompressed P-256 point is 87 base64url characters.
        assert len(body["public_key"]) == 87
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_subscription_queue_and_revocation_round_trip() -> None:
    db, _ = _database()
    client, token, _app = _signed_in_client(db)
    try:
        headers = {"X-CSRF-Token": token}
        created = client.post(
            "/api/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": "key", "auth": "auth"}, "device_label": "Test phone"},
            headers=headers,
        )
        assert created.status_code == 200, created.text
        assert created.json()["endpoint_hash"]

        # Only an https endpoint is accepted.
        rejected = client.post(
            "/api/push/subscriptions",
            json={"endpoint": "http://example.com/push", "keys": {"p256dh": "key", "auth": "auth"}},
            headers=headers,
        )
        assert rejected.status_code == 422

        # A write without the CSRF token is refused.
        assert client.post("/api/push/subscriptions", json={"endpoint": ENDPOINT}).status_code == 403

        assert client.get("/api/push/pending").json()["items"] == []

        queued = client.post("/api/push/test", headers=headers)
        assert queued.status_code == 200, queued.text
        items = client.get("/api/push/pending").json()["items"]
        assert len(items) == 1
        assert items[0]["category"] == "PUSH_TEST"
        assert items[0]["url"] == "/"
        # Reading marks the item delivered, so it is not shown twice.
        assert client.get("/api/push/pending").json()["items"] == []

        revoked = client.post("/api/push/subscriptions/revoke", json={"endpoint": ENDPOINT}, headers=headers)
        assert revoked.json()["revoked"] == 1
        row = db.scalar(select(PushSubscription).where(PushSubscription.endpoint_hash == created.json()["endpoint_hash"]))
        assert row is not None and row.revoked_at is not None
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_logout_revokes_this_session_subscriptions() -> None:
    db, _ = _database()
    client, token, _app = _signed_in_client(db)
    try:
        headers = {"X-CSRF-Token": token}
        client.post(
            "/api/push/subscriptions",
            json={"endpoint": ENDPOINT, "keys": {"p256dh": "key", "auth": "auth"}},
            headers=headers,
        )
        assert client.post("/api/auth/logout", headers=headers).status_code == 200
        row = db.scalar(select(PushSubscription))
        assert row is not None and row.revoked_at is not None
    finally:
        client.__exit__(None, None, None)
        db.close()
