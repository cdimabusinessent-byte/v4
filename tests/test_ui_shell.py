"""UI-5: nav groups, account menu with sign-out, system health sheet."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, Mt5Profile
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

PASSWORD = "correct-horse-battery-staple"


def make_client() -> tuple[TestClient, Session, dict[str, str], str]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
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
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    user = db.scalar(select(AppUser).where(AppUser.email == "owner@example.com"))
    assert user is not None
    headers = {"Authorization": f"Bearer {result['session']['token']}"}
    return client, db, headers, user.tenant_id


def test_shell_markup_groups_and_account_menu():
    client, _db, headers, _tenant = make_client()
    page = client.get("/", headers=headers)
    assert page.status_code == 200, page.text[:300]
    assert page.text.count("nav-label") >= 3
    assert "Monitor" in page.text
    assert "Operate" in page.text
    assert "Workspace" in page.text
    assert 'id="account-menu-button"' in page.text
    assert 'id="sign-out-button"' in page.text
    assert "Sign out" in page.text
    assert 'id="system-health-button"' in page.text
    assert 'id="system-health-dialog"' in page.text
    assert "High-impact controls stay on desktop so a mis-tap cannot place a trade." in page.text


def test_shell_script_and_css():
    client, _db, _headers, _tenant = make_client()
    script = client.get("/static/js/shell.js").text
    assert "/api/auth/logout" in script
    assert "beacon.csrfToken" in script
    assert "/login" in script
    assert "/api/ui/workspaces/administration" in script
    assert "/api/ui/workspaces/command-center" not in script
    css = client.get("/static/css/components.css").text
    assert ".account-menu__dropdown" in css
    assert "#system-health-dialog" in css


def test_health_endpoint_carries_system_health():
    client, _db, headers, _tenant = make_client()
    answer = client.get("/api/ui/workspaces/administration", headers=headers)
    assert answer.status_code == 200, answer.text[:300]
    health = answer.json()["system_health"]
    assert health["environment"]
    assert health["execution_mode"]
    assert health["database_dialect"]
    assert "database_ready" in health
    assert health["reconciliation_status"]


def test_admin_script_uses_real_confirm_dialog():
    client, _db, _headers, _tenant = make_client()
    script = client.get("/static/js/administration.js").text
    assert "window.BeaconConfirm" in script
    assert "BeaconDialogs" not in script
    assert "heading: \"Activate runtime profile\"" in script
    assert "phrase: \"ACTIVATE\"" in script
    assert "heading: \"Delete inactive profile\"" in script
    assert "phrase: \"DELETE\"" in script


def test_admin_page_renders_saved_profile_buttons():
    client, db, headers, tenant_id = make_client()
    user = db.scalar(select(AppUser).where(AppUser.email == "owner@example.com"))
    assert user is not None
    db.add(
        Mt5Profile(
            tenant_id=tenant_id,
            owner_id=user.owner_id,
            label="Visual Demo Profile",
            login=12345,
            password_encrypted="not-used-on-this-page",
            server="Broker-Demo",
            symbols_csv="EURUSD",
            volume_lots=0.01,
            is_active=False,
        )
    )
    db.commit()
    page = client.get("/ui/administration", headers=headers)
    assert page.status_code == 200, page.text[:300]
    assert "Visual Demo Profile" in page.text
    assert "data-profile-activate=" in page.text
    assert "data-profile-delete=" in page.text
    assert ">Activate</button>" in page.text
    assert ">Delete</button>" in page.text
    assert "disabled" not in page.text.split("data-profile-activate=", 1)[1].split(">", 1)[0]
    assert "disabled" not in page.text.split("data-profile-delete=", 1)[1].split(">", 1)[0]


def test_sign_out_revokes_session():
    client, db, headers, _tenant = make_client()
    # Bearer sessions skip CSRF by design; the endpoint must still revoke.
    answer = client.post("/api/auth/logout", headers=headers)
    assert answer.status_code == 200, answer.text[:300]
    assert answer.json() == {"status": "logged_out"}
    # The same token must no longer authenticate.
    after = client.get("/api/me", headers=headers)
    assert after.status_code == 401, after.text[:300]
