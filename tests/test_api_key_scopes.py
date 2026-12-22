"""Focused tests for per-key API scopes.

Covers:
- Migration 000047 adds and removes the ``scopes`` column and backfills
  existing keys with ``[]``.
- Scope storage on create/list, unknown scope refusal, corrupt storage.
- ``require_scoped_write``: scope check, role check, CSRF check.
- Session-only write routes stay read-only for keys, even when the key
  has every scope.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from cryptography.fernet import Fernet

os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", Fernet.generate_key().decode("utf-8"))

from alembic import command
from alembic.config import Config
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import require_scoped_write
from app.config import Settings
from app.main import create_app, get_db
from app.models import AppUser, Base, PersonalApiKey, TenantInvite, TenantMembership
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.api_keys import (
    API_KEY_SCOPES,
    ApiKeyError,
    create_key,
    list_keys,
    normalize_scopes,
    parse_scopes,
)
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenancy import CurrentPrincipal

PROJECT_ROOT = Path(__file__).resolve().parents[1]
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


def _settings() -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        saas_cookie_secure=False,
        mt5_profile_encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"],
    )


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


def _client(db: Session) -> tuple[TestClient, object]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), app


def _principal(db: Session, email: str) -> tuple[CurrentPrincipal, str]:
    auth = MobileAuthService()
    tenant_id = _register(auth, db, email)
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    principal = CurrentPrincipal(
        user_id=user.id,
        user_public_id=user.public_id,
        tenant_id=tenant_id,
        role="OWNER",
        session_id=1,
        email=user.email,
        display_name=user.display_name,
    )
    return principal, tenant_id


def test_scope_helpers_normalize_and_refuse_unknown() -> None:
    assert normalize_scopes(None) == []
    assert normalize_scopes(["settings.write", "operations.write", "settings.write", ""]) == [
        "operations.write",
        "settings.write",
    ]
    try:
        normalize_scopes(["trading.write", "not.a.scope"])
    except ApiKeyError as exc:
        assert "not.a.scope" in str(exc)
    else:
        raise AssertionError("unknown scope must be refused")
    assert parse_scopes("[]") == frozenset()
    assert parse_scopes("not json") == frozenset()
    assert parse_scopes('{"a": 1}') == frozenset()
    assert parse_scopes(json.dumps(["operations.write", "bogus", 7])) == frozenset({"operations.write"})


def test_create_key_stores_and_lists_scopes() -> None:
    db, _ = _make_db()
    principal, _ = _principal(db, "scopes@example.com")
    created = create_key(db, principal, "Script", ["trading.write", "operations.write", "trading.write"])
    assert created["scopes"] == ["operations.write", "trading.write"]
    row = db.scalar(select(PersonalApiKey))
    assert row is not None
    assert json.loads(row.scopes) == ["operations.write", "trading.write"]
    listed = list_keys(db, principal)
    assert listed["keys"][0]["scopes"] == ["operations.write", "trading.write"]
    assert "key" not in listed["keys"][0]

    # No scopes means read-only.
    read_only = create_key(db, principal, "Read only")
    assert read_only["scopes"] == []


def test_create_key_refuses_unknown_scope() -> None:
    db, _ = _make_db()
    principal, _ = _principal(db, "badscope@example.com")
    try:
        create_key(db, principal, "Bad", ["operations.write", "admin.everything"])
    except ApiKeyError as exc:
        assert "admin.everything" in str(exc)
    else:
        raise AssertionError("unknown scope must be refused")
    assert db.scalar(select(PersonalApiKey)) is None


def test_api_create_key_accepts_scopes_and_refuses_unknown_scope() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "apiscopes@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    session_headers = _bearer(db, "apiscopes@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        created = client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "Script", "scopes": ["settings.write", "operations.write"]},
        )
        assert created.status_code == 200, created.text
        assert created.json()["scopes"] == ["operations.write", "settings.write"]

        bad = client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "Bad", "scopes": ["not.a.scope"]},
        )
        assert bad.status_code == 422, bad.text
    db.close()


def test_scoped_key_still_gets_403_on_session_only_write_routes() -> None:
    """Routes that keep require_csrf stay read-only for every key."""
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "readonlyroutes@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    session_headers = _bearer(db, "readonlyroutes@example.com")
    client, app = _client(db)

    with client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        created = client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "Script", "scopes": sorted(API_KEY_SCOPES)},
        )
        assert created.status_code == 200, created.text
        key_headers = {"Authorization": f"Bearer {created.json()['key']}"}

        writes = [
            ("/api/me/api-keys", {"label": "Nope"}),
            ("/api/tenant/members/invites", {"email": "new@example.com", "role": "VIEWER"}),
            ("/api/me/notifications/read", {"notification_id": 1}),
        ]
        for path, payload in writes:
            response = client.post(path, headers=key_headers, json=payload)
            assert response.status_code == 403, f"{path}: {response.status_code} {response.text}"
            assert response.json()["detail"] == API_KEY_READ_ONLY, path
    db.close()


def _scoped_test_app(db: Session, scope: str = "operations.write", *, role_required: bool = True) -> TestClient:
    probe_app = FastAPI()
    probe_app.state.settings = _settings()
    probe_app.state.mobile_auth_service = MobileAuthService()
    probe_app.dependency_overrides[get_db] = lambda: db
    dependency = require_scoped_write(scope, role_required=role_required)

    @probe_app.post("/probe")
    def probe(principal: CurrentPrincipal = Depends(dependency)) -> dict[str, int]:
        return {"user_id": principal.user_id}

    return TestClient(probe_app)


def test_require_scoped_write_checks_scope_and_role_for_keys() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "scopecheck@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    session_headers = _bearer(db, "scopecheck@example.com")
    main_client, app = _client(db)

    with main_client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        with_scope = main_client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "With", "scopes": ["operations.write"]},
        )
        without_scope = main_client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "Without", "scopes": ["trading.write"]},
        )
        plain = main_client.post(
            "/api/me/api-keys",
            headers=session_headers,
            json={"label": "Plain"},
        )
        assert with_scope.status_code == 200, with_scope.text
        assert without_scope.status_code == 200, without_scope.text
        assert plain.status_code == 200, plain.text
        with_headers = {"Authorization": f"Bearer {with_scope.json()['key']}"}
        without_headers = {"Authorization": f"Bearer {without_scope.json()['key']}"}
        plain_headers = {"Authorization": f"Bearer {plain.json()['key']}"}

    scope_client = _scoped_test_app(db, "operations.write")
    allowed = scope_client.post("/probe", headers=with_headers)
    assert allowed.status_code == 200, allowed.text
    denied = scope_client.post("/probe", headers=without_headers)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == "API key does not have the 'operations.write' scope."
    read_only = scope_client.post("/probe", headers=plain_headers)
    assert read_only.status_code == 403, read_only.text
    assert read_only.json()["detail"] == "API key does not have the 'operations.write' scope."
    unauthenticated = scope_client.post("/probe")
    assert unauthenticated.status_code == 401

    # Session callers still pass CSRF and role checks.
    session_allowed = scope_client.post("/probe", headers=session_headers)
    assert session_allowed.status_code == 200, session_allowed.text
    db.close()


def test_require_scoped_write_enforces_role_for_session_and_key() -> None:
    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "roleowner@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    owner_headers = _bearer(db, "roleowner@example.com")
    main_client, app = _client(db)
    with main_client:
        app.state.settings = _settings()
        app.state.mobile_auth_service = auth
        created = main_client.post(
            "/api/me/api-keys",
            headers=owner_headers,
            json={"label": "Scoped", "scopes": ["operations.write"]},
        )
        assert created.status_code == 200, created.text
        with_headers = {"Authorization": f"Bearer {created.json()['key']}"}

        _register(auth, db, "roleviewer@example.com")
        invited = main_client.post(
            "/api/tenant/members/invites",
            headers=owner_headers,
            json={"email": "roleviewer@example.com", "role": "VIEWER"},
        )
        assert invited.status_code == 200, invited.text
        viewer_headers = _bearer(db, "roleviewer@example.com")
        accepted = main_client.post(
            "/api/invites/accept",
            headers=viewer_headers,
            json={"token": invited.json()["token"]},
        )
        assert accepted.status_code == 200, accepted.text
        invite_row = db.scalar(select(TenantInvite).where(TenantInvite.id == invited.json()["invite_id"]))
        assert invite_row is not None
        viewer_headers = _bearer(db, "roleviewer@example.com", tenant_id=invite_row.tenant_id)

    viewer = db.scalar(select(AppUser).where(AppUser.email == "roleviewer@example.com"))
    assert viewer is not None
    membership = db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == viewer.id,
        )
    )
    assert membership is not None
    assert membership.role == "VIEWER"

    strict_client = _scoped_test_app(db, "operations.write", role_required=True)
    denied_session = strict_client.post("/probe", headers=viewer_headers)
    assert denied_session.status_code == 403, denied_session.text
    assert denied_session.json()["detail"] == VIEWER_READ_ONLY

    # A VIEWER's key with the scope is still refused by the role check.
    raw_viewer_key = "beacon_viewer_scoped_key"
    db.add(
        PersonalApiKey(
            tenant_id=tenant_id,
            user_id=viewer.id,
            label="Viewer key",
            key_hash=hashlib.sha256(raw_viewer_key.encode("utf-8")).hexdigest(),
            key_prefix=raw_viewer_key[:12],
            status="ACTIVE",
            scopes=json.dumps(["operations.write"]),
        )
    )
    db.commit()
    viewer_key_headers = {"Authorization": f"Bearer {raw_viewer_key}"}
    denied_viewer_key = strict_client.post("/probe", headers=viewer_key_headers)
    assert denied_viewer_key.status_code == 403, denied_viewer_key.text
    assert denied_viewer_key.json()["detail"] == VIEWER_READ_ONLY
    allowed_viewer_key = _scoped_test_app(db, "operations.write", role_required=False)
    assert allowed_viewer_key.post("/probe", headers=viewer_key_headers).status_code == 200

    # role_required=False allows VIEWER reads, matching the emergency-stop rule.
    relaxed_client = _scoped_test_app(db, "operations.write", role_required=False)
    allowed = relaxed_client.post("/probe", headers=viewer_headers)
    assert allowed.status_code == 200, allowed.text

    # The owner's scoped key passes the strict probe.
    assert strict_client.post("/probe", headers=with_headers).status_code == 200
    assert strict_client.post("/probe", headers=owner_headers).status_code == 200
    db.close()


def test_require_scoped_write_refuses_unknown_scope_and_checks_csrf() -> None:
    try:
        require_scoped_write("not.a.scope")
    except ValueError as exc:
        assert "not.a.scope" in str(exc)
    else:
        raise AssertionError("unknown scope must be refused at route build time")

    db, _ = _make_db()
    auth = MobileAuthService()
    tenant_id = _register(auth, db, "csrfscope@example.com")
    apply_plan(db, tenant_id, "DESK", status="ACTIVE")
    db.commit()
    login = MobileAuthService().login_user(
        db,
        MobileAuthLoginRequest(email="csrfscope@example.com", password=PASSWORD),
    )
    token = login["session"]["token"]
    client = _scoped_test_app(db, "operations.write")
    client.cookies.set(_settings().saas_cookie_name, token)
    missing = client.post("/probe")
    assert missing.status_code == 403, missing.text
    assert missing.json()["detail"] == "CSRF validation failed."
    db.close()


def test_migration_000047_adds_and_drops_scopes_with_default(tmp_path: Path) -> None:
    db_path = tmp_path / "beacon_scopes.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    command.upgrade(config, "20261222_000046_signal_journal_engine_and_profile_rollback")

    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, kind, status, created_at, updated_at) "
                "VALUES ('t-scope', 'Scope Tenant', 'TEAM', 'ACTIVE', datetime('now'), datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO app_users (public_id, tenant_id, owner_id, email, display_name, password_hash, is_active, created_at, updated_at) "
                "VALUES ('u-scope', 't-scope', 'own-scope', 'old@example.com', 'Old', 'x', 1, datetime('now'), datetime('now'))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO personal_api_keys (tenant_id, user_id, label, key_hash, key_prefix, status, created_at) "
                "SELECT 't-scope', id, 'Old key', 'hash-old', 'beacon_old', 'ACTIVE', datetime('now') "
                "FROM app_users WHERE email = 'old@example.com'"
            )
        )

    command.upgrade(config, "head")
    assert "scopes" in {column["name"] for column in inspect(engine).get_columns("personal_api_keys")}
    with engine.connect() as connection:
        stored = connection.execute(text("SELECT scopes FROM personal_api_keys")).scalar_one()
    assert stored == "[]"

    command.downgrade(config, "20261222_000046_signal_journal_engine_and_profile_rollback")
    assert "scopes" not in {column["name"] for column in inspect(engine).get_columns("personal_api_keys")}
    engine.dispose()
