"""UI-5: nav groups, account menu with sign-out, system health sheet."""

from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db, get_mt5_profile_service
from app.models import AppUser, Base, Mt5Profile
from app.schemas import (
    MobileAuthLoginRequest,
    MobileAuthRegisterRequest,
    Mt5ProfileCreateRequest,
)
from app.services.auth import MobileAuthService
from app.services.mt5_profiles import Mt5ProfileService


class FakeMt5Client:
    """Connection test answers OK, with no real broker call."""

    def __init__(self, _settings: Settings) -> None:
        pass

    async def get_account_info(self) -> dict:
        return {
            "equity": 1000.0,
            "balance": 1000.0,
            "trade_mode": 0,
            "login": 12345,
            "server": "Broker-Demo",
        }

    async def get_active_positions_count(self) -> int:
        return 0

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


def test_shell_body_class_is_single_source():
    client, _db, headers, _tenant = make_client()
    command_center = client.get("/ui/command-center", headers=headers)
    assert command_center.status_code == 200, command_center.text[:300]
    assert 'class="no-shell-dock"' in command_center.text
    assert 'has-shell-dock no-shell-dock' not in command_center.text
    assert 'has-shell-dock' not in command_center.text.split('data-workspace=', 1)[0]
    other = client.get("/ui/market-intelligence", headers=headers)
    assert other.status_code == 200, other.text[:300]
    assert 'class="has-shell-dock"' in other.text
    assert 'no-shell-dock' not in other.text


def test_command_center_opts_out_of_global_dock():
    client, _db, headers, _tenant = make_client()
    command_center = client.get("/ui/command-center", headers=headers)
    assert command_center.status_code == 200, command_center.text[:300]
    assert 'data-shell-dock' not in command_center.text
    other = client.get("/ui/market-intelligence", headers=headers)
    assert other.status_code == 200, other.text[:300]
    assert 'data-shell-dock' in other.text


def test_shell_terminal_script_wires_rail_and_dock():
    client, _db, _headers, _tenant = make_client()
    script = client.get("/static/js/shell-terminal.js").text
    # Rail toggle
    assert '#nav-rail' in script
    assert '#rail-toggle' in script
    assert 'nav-rail--pinned' in script
    assert 'aria-expanded' in script
    assert 'aria-label' in script
    # Symbol search
    assert '#symbol-search-form' in script
    assert '#symbol-search' in script
    assert '#symbol-search-options' in script
    assert '#beacon-symbol-data' in script
    # Activity dock
    assert '[data-shell-dock]' in script
    assert 'data-shell-dock-tab' in script
    assert 'data-shell-dock-panel' in script
    assert 'data-shell-dock-close' in script
    assert 'aria-selected' in script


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


def _seeded_profile_client() -> tuple[TestClient, Session, dict[str, str], int]:
    client, db, headers, _tenant = make_client()
    user = db.scalar(select(AppUser).where(AppUser.email == "owner@example.com"))
    assert user is not None
    scope = MobileAuthService().get_session_context(db, headers["Authorization"].removeprefix("Bearer "))["principal"].scope
    settings = Settings(mt5_profile_encryption_key=Fernet.generate_key().decode())
    service = Mt5ProfileService(settings, mt5_client_factory=FakeMt5Client)
    client.app.dependency_overrides[get_mt5_profile_service] = lambda: service
    created = service.create_profile(
        db,
        Mt5ProfileCreateRequest(
            label="Confirm Check Profile",
            login=12345,
            password="broker-secret",
            server="Broker-Demo",
            primary_symbol="EURUSD",
            symbols=["EURUSD"],
            volume_lots=0.01,
            set_active=False,
        ),
        scope,
    )
    return client, db, headers, int(created["id"])


def test_confirm_delete_removes_profile():
    client, db, headers, profile_id = _seeded_profile_client()
    answer = client.request("DELETE", f"/api/mt5/profiles/{profile_id}", json={}, headers=headers)
    assert answer.status_code == 200, answer.text[:300]
    assert answer.json()["deleted_id"] == profile_id
    assert db.get(Mt5Profile, profile_id) is None


def test_confirm_activate_makes_profile_active():
    client, db, headers, profile_id = _seeded_profile_client()
    answer = client.post(f"/api/mt5/profiles/{profile_id}/activate", json={}, headers=headers)
    assert answer.status_code == 200, answer.text[:300]
    payload = answer.json()
    assert payload["item"]["id"] == profile_id
    assert payload["item"]["is_active"] is True
    assert payload["active_profile"]["id"] == profile_id
    assert payload["worker_status"] == "PENDING"
    profile = db.get(Mt5Profile, profile_id)
    assert profile is not None
    assert profile.is_active is True
    assert profile.last_connection_ok is True


def test_activate_script_shows_profile_active_message():
    client, _db, _headers, _tenant = make_client()
    script = client.get("/static/js/administration.js").text
    assert '() => "Profile active. The isolated account worker will use it.' in script
    assert "Profile queued for its isolated account worker" not in script


def test_profile_success_message_stays_visible_before_reload():
    client, _db, _headers, _tenant = make_client()
    script = client.get("/static/js/administration.js").text
    # Save, Activate, Delete, and Save engine delay the reload so the
    # success line can be read. No button reloads at once or after a
    # short flash.
    assert script.count("window.setTimeout(() => window.location.reload(), 3000)") == 1
    assert script.count("reloadAfterMessage()") == 5
    assert script.count("window.location.reload()") == 1
    assert "500" not in script
    assert "scrollIntoView" in script
    save = script.split('#profile-save', 1)[1].split('[data-profile-test]', 1)[0]
    assert 'saved without activation.' in save
    assert "reloadAfterMessage()" in save
    activate = script.split("[data-profile-activate]", 1)[1].split("[data-profile-delete]", 1)[0]
    assert '"Profile active.' in activate
    assert "reloadAfterMessage()" in activate
    delete = script.split("[data-profile-delete]", 1)[1]
    assert '"Profile deleted."' in delete
    assert "reloadAfterMessage()" in delete
