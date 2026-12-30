"""Phase V1 tests for the AI companion page layout and context rail.

Covers: signed-in page layout, unchanged locked panel, right rail source and
missing-data fallback, no hard-coded account numbers, labelled controls, and
keyboard/DOM order.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantEntitlement
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan

PASSWORD = "correct-horse-battery-staple"
EMAIL_A = "phase-v1-a@example.com"
EMAIL_B = "phase-v1-b@example.com"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "app" / "templates" / "pages" / "companion.html"
SCRIPT_PATH = PROJECT_ROOT / "app" / "static" / "js" / "companion.js"
STYLE_PATH = PROJECT_ROOT / "app" / "static" / "css" / "pages.css"


def make_db() -> Session:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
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


def set_plan(db: Session, tenant_id: str, plan: str) -> None:
    apply_plan(db, tenant_id, plan)
    db.commit()


def headers_for(app, db: Session, email: str) -> dict[str, str]:
    login = app.state.mobile_auth_service.login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {login['session']['token']}"}


class _Inspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.label_fors: set[str] = set()
        self.buttons: list[tuple[dict[str, str], str]] = []
        self.tabindex: list[str] = []
        self._button: dict[str, str] | None = None
        self._button_text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = {key: (value or "") for key, value in attrs}
        if values.get("id"):
            self.ids.add(values["id"])
        if tag == "label" and values.get("for"):
            self.label_fors.add(values["for"])
        if tag == "button":
            self._button = values
            self._button_text = []
        if "tabindex" in values:
            self.tabindex.append(values["tabindex"])

    def handle_data(self, data: str) -> None:
        if self._button is not None:
            self._button_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "button" and self._button is not None:
            self.buttons.append((self._button, "".join(self._button_text).strip()))
            self._button = None
            self._button_text = []


def companion_page() -> str:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        # The companion is disabled by default; keep this test deterministic even
        # when an earlier test enabled it on the cached settings object.
        app.state.settings.ai_companion_enabled = False
        app.state.settings.ai_companion_model = ""
        headers = headers_for(app, db, EMAIL_A)
        response = client.get("/ui/companion", headers=headers)
    assert response.status_code == 200, response.text
    return response.text


def test_companion_page_has_three_regions_and_context_rail() -> None:
    html = companion_page()
    assert 'data-companion-context-url="/api/companion/context"' in html
    assert 'id="companion-conversations-panel"' in html
    assert "companion-sidebar--left" in html
    assert 'id="companion-form"' in html
    assert 'id="companion-context-panel"' in html
    assert "companion-sidebar--right" in html
    for block in ("account", "positions", "risk", "market", "signals"):
        assert 'data-context-block="' + block + '"' in html
    assert 'data-companion-context-url' in html
    # Mobile drawer controls point at both sidebars and start closed.
    assert 'aria-controls="companion-conversations-panel"' in html
    assert 'aria-controls="companion-context-panel"' in html
    assert 'aria-expanded="false"' in html
    assert 'id="companion-drawer-backdrop"' in html
    # Server suggestions and the clear unavailable state are present.
    assert "How much am I risking now?" in html
    assert "Companion unavailable" in html
    # No archive control exists, so no archive label is shown.
    assert "archive" not in html.lower()


def test_companion_locked_panel_is_unchanged() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    row = db.get(TenantEntitlement, tenant_id)
    assert row is not None
    row.features_json = json.dumps(["exec.paper"])
    db.add(row)
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        page = client.get("/ui/companion", headers=headers)
    assert page.status_code == 200, page.text
    assert "locked-panel" in page.text
    assert "Beacon AI companion" in page.text
    assert "companion-form" not in page.text
    assert "companion-app" not in page.text
    assert "companion-context-panel" not in page.text


def test_context_rail_shows_not_available_for_missing_data() -> None:
    db = make_db()
    tenant_id = register(db, EMAIL_A)
    set_plan(db, tenant_id, "TRADER")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        headers = headers_for(app, db, EMAIL_A)
        response = client.get("/api/companion/context", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["account"]["equity"] is None
    assert body["account"]["balance"] is None
    assert body["account"]["day_pnl"] is None
    assert body["risk"]["used_pct_today"] is None
    assert body["positions"] == []
    assert body["signals"] == []
    assert body["market"] is None
    assert body["stale"] is True

    script = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "function renderContext" in script
    assert "Not available." in script
    assert "data-companion-context-url" in SCRIPT_PATH.read_text(encoding="utf-8") or "/api/companion/context" in script
    for key in ("account", "positions", "risk", "market", "signals"):
        assert re.search(r'setBlock\s*\(\s*"' + key + r'"', script), key
    assert "risk used today: not available" in script.lower()
    assert "no market snapshot is available" in script.lower()


def test_companion_template_has_no_hard_coded_account_numbers() -> None:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    for number in ("1180", "1250", "999", "1000", "70.0"):
        assert number not in template
    # The rail starts as a loading placeholder, not a mock value.
    assert "Loading verified context…" in template
    assert "As of: Loading…" in template
    script = SCRIPT_PATH.read_text(encoding="utf-8")
    for number in ("1180", "1250", "999", "1000"):
        assert number not in script


def test_companion_controls_have_labels() -> None:
    html = companion_page()
    inspector = _Inspector()
    inspector.feed(html)
    for field_id in (
        "companion-message",
        "companion-mode",
        "companion-personality",
        "companion-mode-filter",
    ):
        assert field_id in inspector.ids
        assert field_id in inspector.label_fors, field_id
    for attrs, text in inspector.buttons:
        assert text or attrs.get("aria-label"), attrs
    # All five modes are available in the left filter.
    for mode in ("advice", "market", "education", "chat", "events"):
        assert 'value="' + mode + '"' in html
    # Copy is added for assistant messages with a clear label.
    script = SCRIPT_PATH.read_text(encoding="utf-8")
    assert 'aria-label="Copy answer"' in script
    assert "Answer copied." in script


def test_companion_keyboard_order_follows_layout() -> None:
    html = companion_page()
    left = html.index('id="companion-conversations-panel"')
    form = html.index('id="companion-form"')
    context = html.index('id="companion-context-panel"')
    assert left < form < context
    mobile = html.index('id="companion-open-conversations"')
    assert mobile < left
    inspector = _Inspector()
    inspector.feed(html)
    for value in inspector.tabindex:
        assert not value.isdigit() or int(value) <= 0, value

    css = STYLE_PATH.read_text(encoding="utf-8")
    assert ".companion-sidebar.is-open" in css
    assert "visibility: hidden" in css
    script = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "closeDrawers" in script
    assert 'event.key !== "Escape"' in script
    assert "aria-expanded" in script
