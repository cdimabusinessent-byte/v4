"""UI-4: sign-in styling, Research preview, Administration steps."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

PASSWORD = "correct-horse-battery-staple"


def make_client() -> tuple[TestClient, Session]:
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
    return client, headers, user.tenant_id  # type: ignore[return-value]


def test_login_inline_style_moved_to_css():
    client, _headers, _tenant = make_client()
    page = client.get("/login")
    assert page.status_code == 200
    assert "auth-panel" in page.text
    assert 'style="max-width:32rem' not in page.text
    css = client.get("/static/css/components.css").text
    assert ".login-panel" in css or ".auth-panel" in client.get("/static/css/pages.css").text


def test_research_preview_and_admin_steps():
    client, headers, _tenant = make_client()

    research = client.get("/ui/research-lab", headers=headers)
    assert research.status_code == 200
    assert 'id="backtest-preview"' in research.text

    script = client.get("/static/js/research.js").text
    assert "showPreview" in script
    assert "Preview — nothing has run yet" in script

    admin = client.get("/ui/administration", headers=headers)
    assert admin.status_code == 200
    assert admin.text.count("stepper-label") == 3
    assert "Step 1 · Account" in admin.text
    assert "Step 2 · Connection" in admin.text
    assert "Step 3 · Symbols and volume" in admin.text

    css = client.get("/static/css/components.css").text
    assert ".stepper-label" in css


def test_desktop_only_controls_show_reason_and_disable_on_phone():
    client, headers, _tenant = make_client()

    for path in ("/ui/administration", "/ui/positions-execution"):
        page = client.get(path, headers=headers)
        assert page.status_code == 200
        assert 'class="desktop-restricted-note"' in page.text
        assert "Available on a desktop browser" in page.text

    css = client.get("/static/css/components.css").text
    assert ".desktop-restricted { display: none !important; }" not in css
    assert ".desktop-restricted-note" in css

    script = client.get("/static/js/mobile-ux.js").text
    assert "syncDesktopRestricted" in script
    assert 'toggleAttribute("inert", restricted)' in script
    assert "node.disabled = restricted" in script

    screens = client.get("/static/js/mobile-screens.js").text
    assert ".desktop-restricted-note" in screens
    assert ".config-warning" in screens
