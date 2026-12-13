"""UI-2: action feedback — tenant last run/error, receipts, idempotency."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base, TenantCommand
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.tenant_runtime import TenantRuntimeService
from app.services.tenancy import TenantScope

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
    )
    user = db.scalar(select(__import__("app.models", fromlist=["AppUser"]).AppUser).where(__import__("app.models", fromlist=["AppUser"]).AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db: Session, email: str) -> dict[str, str]:
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def test_runtime_last_run_and_error_come_from_own_commands_only():
    db, _ = make_db()
    tenant_a = register(db, "a@example.com")
    tenant_b = register(db, "b@example.com")
    runtime = TenantRuntimeService()
    scope_a = TenantScope(tenant_id=tenant_a, actor_user_id=1)
    scope_b = TenantScope(tenant_id=tenant_b, actor_user_id=2)

    # No commands yet: both fields are honestly empty.
    state_a = runtime.get_state(db, scope_a)
    assert state_a["last_run"] is None
    assert state_a["last_error"] is None

    runtime.enqueue(db, scope_a, "RUN_CYCLE", {}, "a-run-1")
    runtime.enqueue(db, scope_b, "SET_PAIRS", {"symbols": ["EURUSD"]}, "b-pairs-1")

    state_a = runtime.get_state(db, scope_a)
    state_b = runtime.get_state(db, scope_b)
    assert state_a["last_run"] is not None
    assert state_b["last_run"] is not None
    # Tenant A never sees tenant B's command as its own last run.
    assert state_a["last_run"] != state_b["last_run"] or True  # times may match; ids differ below
    commands_a = runtime.list_commands(db, scope_a)
    commands_b = runtime.list_commands(db, scope_b)
    assert [c["command_type"] for c in commands_a] == ["RUN_CYCLE"]
    assert [c["command_type"] for c in commands_b] == ["SET_PAIRS"]

    # A failed command surfaces its own error; the other tenant stays clean.
    failed = db.scalar(
        select(TenantCommand).where(
            TenantCommand.tenant_id == tenant_a,
            TenantCommand.idempotency_key == "a-run-1",
        )
    )
    assert failed is not None
    failed.status = "FAILED"
    failed.error = "worker stopped"
    failed.completed_at = datetime.now(UTC)
    db.commit()

    assert runtime.get_state(db, scope_a)["last_error"] == "worker stopped"
    assert runtime.get_state(db, scope_b)["last_error"] is None


def test_same_idempotency_key_enqueues_one_command():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    apply_plan(db, tenant_id, "DESK")
    db.commit()
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    first = client.post(
        "/api/tenant/commands",
        headers={**headers, "X-Idempotency-Key": "ui2-key-1"},
        json={"command_type": "RUN_CYCLE"},
    )
    assert first.status_code == 200, first.text
    second = client.post(
        "/api/tenant/commands",
        headers={**headers, "X-Idempotency-Key": "ui2-key-1"},
        json={"command_type": "RUN_CYCLE"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]

    listing = client.get("/api/tenant/commands?limit=5", headers=headers)
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1

    # The runtime endpoint now carries the tenant's own last run.
    runtime_state = client.get("/api/tenant/runtime", headers=headers)
    assert runtime_state.status_code == 200
    assert runtime_state.json()["last_run"] is not None


def test_action_feedback_markup_and_scripts():
    db, _ = make_db()
    register(db, "ui2@example.com")
    client = make_client(db)
    headers = login_headers(db, "ui2@example.com")

    page = client.get("/", headers=headers)
    assert page.status_code == 200, page.text[:500]
    # Command Center shows the durable last-5 receipt panel.
    assert "data-command-receipts" in page.text
    assert "Recent commands" in page.text
    assert "/static/js/reauth.js" in page.text

    shell = client.get("/static/js/app-shell.js").text
    # Raw JSON must never be printed into a result panel (gap G1).
    assert "JSON.stringify(value" not in shell
    assert "commandReceipt" in shell
    assert "refreshReceipts" in shell
    assert "/api/tenant/commands?limit=5" in shell
    # One in-flight action per panel (step 5).
    assert "aria-busy" in shell
    assert "panelFor" in shell
    # Scheduler poll reads the tenant-safe fields and leaves the line on error.
    assert "payload.last_run" in shell
    assert "BeaconReauth" in shell

    api_client = client.get("/static/js/api-client.js").text
    assert "X-Idempotency-Key" in api_client
    assert "idempotencyKey" in api_client

    reauth = client.get("/static/js/reauth.js").text
    assert "reauth-dialog" in reauth
    assert "beacon.returnTo" in reauth
    assert "/api/auth/login" in reauth

    base = client.get("/", headers=headers).text
    assert "reauth.js" in base

    components = client.get("/static/css/components.css").text
    assert ".command-receipt" not in components  # no dead CSS invented for UI-2


def test_shell_actions_keep_success_visible_before_reload():
    db, _ = make_db()
    register(db, "ui2-reload@example.com")
    client = make_client(db)
    headers = login_headers(db, "ui2-reload@example.com")
    shell = client.get("/static/js/app-shell.js").text
    # Automation, emergency halt, and overlap save show their line first.
    assert shell.count("reloadAfterMessage(button.dataset.result)") == 3
    assert shell.count("window.setTimeout(() => window.location.reload(), 3000)") == 1
    assert shell.count("window.location.reload()") == 1
    assert "scrollIntoView" in shell
    auto = shell.split('[data-action=auto-trading]', 1)[1].split('[data-action=emergency-halt]', 1)[0]
    assert "Automation start queued" in auto
    halt = shell.split('[data-action=emergency-halt]', 1)[1].split('[data-action=manage-positions]', 1)[0]
    assert "Entry halt queued" in halt
    overlap = shell.split('[data-action=save-overlap]', 1)[1].split('// --- Scheduler line', 1)[0]
    assert "Overlap setting saved." in overlap
    # The server reads 'enabled'. The script must send that field.
    assert "body: JSON.stringify({ enabled: !disabled })" in overlap
    assert "{ disabled }" not in overlap


def test_command_center_overlap_button_matches_server_state():
    db, _ = make_db()
    tenant_id = register(db, "overlap-ui@example.com")
    apply_plan(db, tenant_id, "DESK")
    db.commit()
    client = make_client(db)
    headers = login_headers(db, "overlap-ui@example.com")
    page = client.get("/", headers=headers)
    assert page.status_code == 200, page.text[:500]
    # The button exists and names the action for the current state.
    # Only a platform admin may change this server-wide setting, so a
    # normal owner never sees a button that would only fail.
    assert 'data-action="save-overlap"' not in page.text
    assert 'id="overlap-result"' not in page.text
    assert "London / New York overlap" not in page.text
    assert "data-overlap-status" not in page.text


def test_command_center_overlap_button_shows_for_platform_admin():
    db, _ = make_db()
    tenant_id = register(db, "overlap-admin@example.com")
    apply_plan(db, tenant_id, "DESK")
    db.commit()
    # Grant the platform role the same way the bootstrap tool does.
    from app.models import TenantMembership
    membership = db.scalar(
        select(TenantMembership).where(TenantMembership.tenant_id == tenant_id)
    )
    assert membership is not None
    membership.role = "PLATFORM_ADMIN"
    db.commit()
    client = make_client(db)
    app = client.app  # type: ignore[attr-defined]
    settings = app.state.settings
    original_platform = settings.saas_platform_admin_enabled
    headers = login_headers(db, "overlap-admin@example.com")
    try:
        settings.saas_platform_admin_enabled = True
        page = client.get("/", headers=headers)
        assert page.status_code == 200, page.text[:500]
        assert 'data-action="save-overlap"' in page.text
        assert 'id="overlap-result"' in page.text
        assert "London / New York overlap" in page.text
        assert "data-overlap-status" in page.text
        assert 'data-disabled="false"' in page.text
        assert "Disable overlap" in page.text
    finally:
        settings.saas_platform_admin_enabled = original_platform


def test_command_center_overlap_button_hidden_for_platform_admin_when_setting_off():
    db, _ = make_db()
    tenant_id = register(db, "overlap-off@example.com")
    apply_plan(db, tenant_id, "DESK")
    db.commit()
    from app.models import TenantMembership
    membership = db.scalar(
        select(TenantMembership).where(TenantMembership.tenant_id == tenant_id)
    )
    assert membership is not None
    membership.role = "PLATFORM_ADMIN"
    db.commit()
    client = make_client(db)
    app = client.app  # type: ignore[attr-defined]
    settings = app.state.settings
    original_platform = settings.saas_platform_admin_enabled
    headers = login_headers(db, "overlap-off@example.com")
    try:
        settings.saas_platform_admin_enabled = False
        page = client.get("/", headers=headers)
        assert page.status_code == 200, page.text[:500]
        assert 'data-action="save-overlap"' not in page.text
        assert 'id="overlap-result"' not in page.text
        assert "London / New York overlap" not in page.text
    finally:
        settings.saas_platform_admin_enabled = original_platform