"""Focused tests for the red-team hardening changes.

Covers:
- MFA challenge lockout, including that a locked challenge stays dead
  after the rate-limit window ends.
- Password-reset rate limits per client IP (request and confirm).
- API keys get 403 on write routes (one rule in require_csrf).
- VIEWER members get 403 on tenant write routes (require_write_role).
"""

from __future__ import annotations

import os
import time

from cryptography.fernet import Fernet

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import AppUser, Base, MfaChallenge, TenantInvite
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.mfa import MfaService
from app.services.plans import apply_plan
from app.services.rate_limit import AuthRateLimiter

PASSWORD = "correct-horse-battery-staple"
API_KEY_READ_ONLY = "API keys have read-only access. Sign in to change this."
VIEWER_READ_ONLY = "Your role is read-only and cannot change this setting."


def _make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(auth: MobileAuthService, db: Session, email: str) -> str:
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def _bearer(db: Session, email: str, tenant_id: str | None = None) -> dict[str, str]:
    result = MobileAuthService().login_user(
        db,
        MobileAuthLoginRequest(email=email, password=PASSWORD, tenant_id=tenant_id),
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def _settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        saas_cookie_secure=False,
        mt5_profile_encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"],
    )


def _client(db: Session) -> tuple[TestClient, object]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), app


def _mfa_user(db: Session, email: str) -> tuple[MobileAuthService, MfaService, str]:
    """Create a user with MFA enabled and return (auth service, MFA service, TOTP secret)."""
    auth = MobileAuthService()
    _register(auth, db, email)
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    key = os.environ["MT5_PROFILE_ENCRYPTION_KEY"]
    service = MfaService(encryption_key=key)
    setup = service.setup(db, user)
    secret = setup["secret"]
    assert service.verify_setup(db, user, service.totp_code(secret)) is True
    return auth, service, secret


def test_mfa_challenge_lockout_survives_rate_limit_window() -> None:
    db, _ = _make_db()
    auth, service, secret = _mfa_user(db, "lockout@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        app.state.auth_rate_limiter = AuthRateLimiter(max_attempts=2, window_seconds=1)

        login = client.post(
            "/api/auth/login",
            json={"email": "lockout@example.com", "password": PASSWORD},
        )
        assert login.status_code == 200, login.text
        assert login.json().get("mfa_required") is True
        mfa_token = login.json()["mfa_token"]

        # Two wrong codes reach the limit and kill the challenge.
        for _ in range(2):
            wrong = client.post(
                "/api/auth/mfa/verify",
                json={"mfa_token": mfa_token, "code": "000000"},
            )
            assert wrong.status_code == 400, wrong.text

        db.expire_all()
        challenge = db.scalar(select(MfaChallenge))
        assert challenge is not None
        assert challenge.used_at is not None, "the challenge is invalidated at the limit"

        # While the window is active, the challenge key returns 429.
        blocked = client.post(
            "/api/auth/mfa/verify",
            json={"mfa_token": mfa_token, "code": "000000"},
        )
        assert blocked.status_code == 429, blocked.text

        # After the window, the limiter row is stale, but the challenge stays dead.
        time.sleep(1.1)
        after_window = client.post(
            "/api/auth/mfa/verify",
            json={"mfa_token": mfa_token, "code": service.totp_code(secret)},
        )
        assert after_window.status_code == 400, after_window.text
        assert after_window.json()["detail"] == "Invalid or expired MFA challenge."
        assert app.state.settings.saas_cookie_name not in after_window.headers.get("set-cookie", "")
    db.close()


def test_password_reset_request_limits_per_ip_not_per_email() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    _register(auth, db, "target1@example.com")
    _register(auth, db, "target2@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        app.state.auth_rate_limiter = AuthRateLimiter(max_attempts=2, window_seconds=60)

        first = client.post("/api/auth/password-reset/request", json={"email": "target1@example.com"})
        second = client.post("/api/auth/password-reset/request", json={"email": "target2@example.com"})
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text

        # A third request to a new email is still blocked: the key is the IP.
        third = client.post("/api/auth/password-reset/request", json={"email": "target3@example.com"})
        assert third.status_code == 429, third.text
        assert "Too many password reset requests" in third.json()["detail"]
    db.close()


def test_password_reset_confirm_limits_per_ip() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        app.state.auth_rate_limiter = AuthRateLimiter(max_attempts=2, window_seconds=60)

        for token in ("bad-token-1", "bad-token-2"):
            failed = client.post(
                "/api/auth/password-reset/confirm",
                json={"token": token, "new_password": "a-brand-new-password"},
            )
            assert failed.status_code == 400, failed.text

        blocked = client.post(
            "/api/auth/password-reset/confirm",
            json={"token": "bad-token-3", "new_password": "a-brand-new-password"},
        )
        assert blocked.status_code == 429, blocked.text
        assert "Too many password reset attempts" in blocked.json()["detail"]
    db.close()


def test_api_key_gets_403_on_write_routes_and_reads_still_work() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "keywrite@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    session_headers = _bearer(db, "keywrite@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth

        created = client.post("/api/me/api-keys", headers=session_headers, json={"label": "Script"})
        assert created.status_code == 200, created.text
        key_headers = {"Authorization": f"Bearer {created.json()['key']}"}

        # A session can still write.
        allowed = client.post(
            "/api/operations/events",
            headers=session_headers,
            json={"category": "SECURITY", "message": "session write works"},
        )
        assert allowed.status_code == 200, allowed.text

        # Reads with a key still work.
        assert client.get("/api/me", headers=key_headers).status_code == 200
        assert client.get("/api/operations/events", headers=key_headers).status_code == 200

        writes = [
            ("/api/operations/events", {"category": "SECURITY", "message": "probe"}, "API key does not have the 'operations.write' scope."),
            ("/api/positions/manage", {"broker_tickets": ["X"], "reason": "probe"}, "API key does not have the 'trading.write' scope."),
            ("/api/risk/emergency-stop", {"enabled": True, "reason": "probe"}, "API key does not have the 'risk.write' scope."),
            ("/api/tenant/members/invites", {"email": "new@example.com", "role": "VIEWER"}, API_KEY_READ_ONLY),
        ]
        for path, payload, detail in writes:
            response = client.post(path, headers=key_headers, json=payload)
            assert response.status_code == 403, f"{path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == detail, path
    db.close()


def test_viewer_gets_403_on_write_routes_but_can_read() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "owner-viewer@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    owner_headers = _bearer(db, "owner-viewer@example.com")

    _register(auth, db, "viewer-write@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth

        invited = client.post(
            "/api/tenant/members/invites",
            headers=owner_headers,
            json={"email": "viewer-write@example.com", "role": "VIEWER"},
        )
        assert invited.status_code == 200, invited.text

        viewer_headers = _bearer(db, "viewer-write@example.com")
        accepted = client.post(
            "/api/invites/accept",
            headers=viewer_headers,
            json={"token": invited.json()["token"]},
        )
        assert accepted.status_code == 200, accepted.text
        invite_row = db.scalar(select(TenantInvite).where(TenantInvite.id == invited.json()["invite_id"]))
        assert invite_row is not None
        viewer_headers = _bearer(db, "viewer-write@example.com", tenant_id=invite_row.tenant_id)

        # Reads still work for VIEWER.
        assert client.get("/api/me", headers=viewer_headers).status_code == 200
        assert client.get("/api/operations/events", headers=viewer_headers).status_code == 200

        writes = [
            ("/api/operations/events", {"category": "SECURITY", "message": "probe"}),
            ("/api/positions/manage", {"broker_tickets": ["X"], "reason": "probe"}),
        ]
        for path, payload in writes:
            response = client.post(path, headers=viewer_headers, json=payload)
            assert response.status_code == 403, f"{path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == VIEWER_READ_ONLY, path
    db.close()
