"""P0.1/P0.2 route-security matrix and fail-closed authorization tests.

These are the negative counterpart to the route inventory in
PRODUCTION_READINESS_PLAN.md. They fail if a private route loses its
authentication dependency, if the production posture starts trusting the
legacy IP/control-key path again, or if a tenant OWNER can reach a
platform-only route.
"""

from __future__ import annotations

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app as production_app
from app.main import create_app, get_db
from app.models import Base, TenantMembership
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService


AUTH_DEPENDENCIES = {
    "require_current_principal",
    "require_csrf",
    "require_write_role",
    "require_scoped_write",
    "require_platform_access",
    "require_platform_write",
    "require_tenant_or_platform",
    "require_mobile_session",
    "require_legacy_dashboard_access",
    "enforce_write_access",
    "enforce_operator_access",
    # Mobile logout resolves the token header here and validates/revokes the
    # session inside the handler; missing or unknown tokens still return 401.
    "_extract_session_token",
}

PUBLIC_ROUTES = {
    ("/health", "GET"),
    ("/login", "GET"),
    ("/register", "GET"),
    # PWA assets stay public by design: a manifest fetch carries no credentials,
    # the worker must register before sign-in, and the offline page is static.
    ("/manifest.webmanifest", "GET"),
    ("/sw.js", "GET"),
    ("/offline", "GET"),
    ("/api/auth/login", "POST"),
    ("/api/auth/register", "POST"),
    # Password reset is public by design: the caller has no session yet. The
    # request endpoint answers the same for every email, and the confirm
    # endpoint needs a single-use token that goes only to the mailbox owner.
    ("/api/auth/password-reset/request", "POST"),
    ("/api/auth/password-reset/confirm", "POST"),
    # MFA verify is public by design: the caller has no session yet. The
    # single-use challenge token from the password step is the credential,
    # and the route is rate-limited per challenge and per IP.
    ("/api/auth/mfa/verify", "POST"),
    ("/api/mobile/auth/login", "POST"),
    ("/api/mobile/auth/register", "POST"),
    # The plan catalog and the pricing page are public by design: they carry
    # catalog values only, never tenant plan state or usage.
    ("/api/plans", "GET"),
    ("/pricing", "GET"),
    # The provider list names the gateways this deployment can sell through. It
    # holds no key and no tenant state.
    ("/api/billing/providers", "GET"),
    # A provider calls the webhook with no session. The shared secret over the
    # raw body is the only credential, so an unsigned call gets 401.
    ("/api/billing/webhook/{provider}", "POST"),
    # The invite preview and accept page are public by design: the invite
    # token in the URL is the credential. The preview shows only the email,
    # role and workspace name the invite carries, never a member list.
    ("/api/invites/{token}", "GET"),
    ("/invite/{token}", "GET"),
    # The public home, status, privacy and terms pages carry no tenant data.
    # A signed-in visitor on / is redirected to the Command Center.
    ("/", "GET"),
    ("/status", "GET"),
    ("/privacy", "GET"),
    ("/terms", "GET"),
    # A shared track record uses its unguessable token as the credential and
    # shows only simulated aggregate values, never tenant identity or raw rows.
    ("/share/track-record/{token}", "GET"),
    # The public leaderboard shows only opted-in pseudonyms and paper metrics,
    # never tenant ids, emails, or live results.
    ("/api/leaderboard", "GET"),
}


def _database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _register(auth: MobileAuthService, db: Session, email: str) -> dict:
    return auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password="correct-horse-battery-staple",
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )


def _direct_dependency_names(route: APIRoute) -> set[str]:
    return {
        getattr(dependency.call, "__name__", str(dependency.call))
        for dependency in route.dependant.dependencies
    }


def test_every_non_public_route_declares_authentication() -> None:
    offenders: list[str] = []
    for route in production_app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods or []):
            if (route.path, method) in PUBLIC_ROUTES:
                continue
            if not (_direct_dependency_names(route) & AUTH_DEPENDENCIES):
                offenders.append(f"{method} {route.path}")

    assert offenders == [], f"Routes without an authentication dependency: {offenders}"


def test_anonymous_requests_fail_closed_in_production_posture() -> None:
    app = create_app()
    with TestClient(app) as client:
        settings = app.state.settings
        original_legacy = settings.legacy_control_api_enabled
        settings.legacy_control_api_enabled = False
        try:
            probes: list[tuple[str, str, dict | None]] = [
                ("get", "/ui/command-center", None),
                ("get", "/api/status", None),
                ("get", "/metrics", None),
                ("get", "/api/journal/executions", None),
                ("get", "/api/operations/events", None),
                ("post", "/api/operations/events", {"category": "SECURITY", "message": "probe"}),
                ("post", "/api/positions/manage", {"broker_tickets": ["X"], "reason": "probe"}),
                ("get", "/api/risk/emergency-stop", None),
                ("post", "/api/risk/emergency-stop", {"enabled": True, "reason": "probe"}),
                ("post", "/api/bot/pairs", {"symbols": []}),
                ("post", "/api/settings/pro-analysis-overlap", {"enabled": True}),
                ("post", "/api/ml/train", {}),
                ("post", "/api/analysis/pro/execute", {"symbol": "GBPUSDm"}),
                ("get", "/api/mobile/auth/session", None),
                ("post", "/api/mobile/auth/logout", None),
            ]
            for method, path, payload in probes:
                response = (
                    getattr(client, method)(path, json=payload)
                    if payload is not None
                    else getattr(client, method)(path)
                )
                assert response.status_code == 401, (
                    f"{method.upper()} {path} returned {response.status_code}: {response.text[:200]}"
                )

            legacy = client.get("/legacy-dashboard")
            assert legacy.status_code == 410
            assert legacy.headers.get("sunset") == "Sat, 01 Jan 2027 00:00:00 GMT"
        finally:
            settings.legacy_control_api_enabled = original_legacy


def test_tenant_owner_cannot_reach_platform_routes_until_explicitly_bootstrapped() -> None:
    db, _ = _database()
    auth = MobileAuthService()
    registered = _register(auth, db, "owner@example.com")
    token = registered["session"]["token"]

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        settings = app.state.settings
        original_legacy = settings.legacy_control_api_enabled
        original_platform = settings.saas_platform_admin_enabled
        settings.legacy_control_api_enabled = False
        settings.saas_platform_admin_enabled = True
        headers = {"Authorization": f"Bearer {token}"}
        try:
            membership = db.scalar(select(TenantMembership))
            assert membership is not None
            assert membership.role == "OWNER"

            denied = client.get("/api/operations/database-readiness", headers=headers)
            assert denied.status_code == 403
            assert "Platform administrator" in denied.json()["detail"]

            membership.role = "PLATFORM_ADMIN"
            db.add(membership)
            db.commit()

            allowed = client.get("/api/operations/database-readiness", headers=headers)
            assert allowed.status_code == 200, allowed.text
            assert allowed.json()["dialect"] == "sqlite"

            settings.saas_platform_admin_enabled = False
            disabled = client.get("/api/operations/database-readiness", headers=headers)
            assert disabled.status_code == 403
        finally:
            settings.legacy_control_api_enabled = original_legacy
            settings.saas_platform_admin_enabled = original_platform
    db.close()


def test_legacy_control_path_requires_flag_allowed_ip_and_key() -> None:
    app = create_app()
    with TestClient(app) as client:
        settings = app.state.settings
        original_legacy = settings.legacy_control_api_enabled
        original_key = settings.control_api_key
        original_overlap = settings.pro_analysis_execution_disable_overlap
        settings.legacy_control_api_enabled = True
        settings.control_api_key = "top-secret"
        try:
            missing_key = client.post("/api/settings/pro-analysis-overlap", json={"enabled": True})
            assert missing_key.status_code == 401
            assert "administrator" in missing_key.json()["detail"].lower()

            accepted = client.post(
                "/api/settings/pro-analysis-overlap",
                json={"enabled": True},
                headers={"X-Control-Key": "top-secret"},
            )
            assert accepted.status_code == 200
            assert accepted.json()["overlap_enabled"] is True

            settings.legacy_control_api_enabled = False
            stale_key = client.post(
                "/api/settings/pro-analysis-overlap",
                json={"enabled": True},
                headers={"X-Control-Key": "top-secret"},
            )
            assert stale_key.status_code == 401
            assert "administrator" in stale_key.json()["detail"].lower()
        finally:
            settings.legacy_control_api_enabled = original_legacy
            settings.control_api_key = original_key
            settings.pro_analysis_execution_disable_overlap = original_overlap


def test_authenticated_legacy_dashboard_redirects_in_production_posture() -> None:
    db, _ = _database()
    auth = MobileAuthService()
    registered = _register(auth, db, "dashboard@example.com")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        settings = app.state.settings
        original_legacy = settings.legacy_control_api_enabled
        settings.legacy_control_api_enabled = False
        try:
            response = client.get(
                "/legacy-dashboard",
                headers={"Authorization": f"Bearer {registered['session']['token']}"},
                follow_redirects=False,
            )
            assert response.status_code == 307
            assert response.headers["location"] == "/ui/command-center"
            assert response.headers["sunset"] == "Sat, 01 Jan 2027 00:00:00 GMT"
        finally:
            settings.legacy_control_api_enabled = original_legacy
    db.close()


def test_mobile_logout_requires_and_validates_a_session_token() -> None:
    db, _ = _database()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = MobileAuthService()
        missing = client.post("/api/mobile/auth/logout")
        assert missing.status_code == 401
        assert missing.json()["detail"] == "Session token is required."

        bogus = client.post(
            "/api/mobile/auth/logout",
            headers={"Authorization": "Bearer not-a-real-session"},
        )
        assert bogus.status_code == 401
        assert bogus.json()["detail"] == "Invalid session token."
    db.close()


def test_route_matrix_covers_the_live_application() -> None:
    """Guard against the matrix silently passing on an empty/partial route list."""
    api_routes = [route for route in production_app.routes if isinstance(route, APIRoute)]
    assert len(api_routes) >= 70
    assert any(route.path == "/api/journal/executions" for route in api_routes)
    assert any(route.path == "/legacy-dashboard" for route in api_routes)
