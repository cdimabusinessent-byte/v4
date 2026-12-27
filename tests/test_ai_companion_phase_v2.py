"""Phase V2 tests for the companion orb.

Covers: no external script, CSP-safe scripts, orb state matching the request
state text, reduced-motion support, Canvas guards, pause/cap/unload hooks, and
the page working when the orb script is removed.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan

PASSWORD = "correct-horse-battery-staple"
EMAIL = "phase-v2@example.com"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "app" / "templates" / "pages" / "companion.html"
ORB_SCRIPT_PATH = PROJECT_ROOT / "app" / "static" / "js" / "companion-orb.js"
COMPANION_SCRIPT_PATH = PROJECT_ROOT / "app" / "static" / "js" / "companion.js"
STYLE_PATH = PROJECT_ROOT / "app" / "static" / "css" / "pages.css"


def open_companion(enabled: bool = True):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=EMAIL,
            password=PASSWORD,
            display_name="phase-v2",
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == EMAIL))
    assert user is not None
    apply_plan(db, user.tenant_id, "TRADER")
    db.commit()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    return client, app, db


def companion_page(enabled: bool = True):
    client, app, db = open_companion(enabled)
    with client:
        app.state.settings.ai_companion_enabled = enabled
        app.state.settings.ai_companion_model = "test-model" if enabled else ""
        login = app.state.mobile_auth_service.login_user(
            db, MobileAuthLoginRequest(email=EMAIL, password=PASSWORD)
        )
        headers = {"Authorization": f"Bearer {login['session']['token']}"}
        response = client.get("/ui/companion", headers=headers)
    assert response.status_code == 200, response.text
    return response


def test_companion_page_loads_local_orb_script_only() -> None:
    response = companion_page()
    html = response.text
    assert 'id="companion-presence"' in html
    assert 'id="companion-orb"' in html
    assert 'id="companion-orb-label"' in html
    assert ">Idle<" in html
    assert "companion-orb.js" in html
    assert "https://unpkg.com" not in html
    assert "http://" not in html

    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, flags=re.S | re.I)
    assert scripts
    for attrs, _body in scripts:
        if "src=" in attrs:
            source = re.search(r'src="([^"]+)"', attrs)
            assert source is not None
            assert source.group(1).startswith("/static/"), source.group(1)
        else:
            assert 'type="application/json"' in attrs, attrs

    csp = response.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    for path in (ORB_SCRIPT_PATH, COMPANION_SCRIPT_PATH):
        script = path.read_text(encoding="utf-8")
        assert "eval(" not in script
        assert "new Function" not in script


def test_orb_state_follows_request_state_and_text_status() -> None:
    script = COMPANION_SCRIPT_PATH.read_text(encoding="utf-8")
    assert 'const ORB_LABELS = { idle: "Idle", listening: "Listening", thinking: "Thinking", speaking: "Speaking", error: "Error", event: "Event" };' in script
    assert "function setOrbState" in script or "const setOrbState" in script
    assert "setOrbState(orbState || (kind === \"error\" ? \"error\" : \"idle\"));" in script
    assert 'setStatus("Beacon AI is reading your data.", "", "thinking");' in script
    assert 'orbLabel.textContent = ORB_LABELS[state];' in script

    orb = ORB_SCRIPT_PATH.read_text(encoding="utf-8")
    assert 'const STATES = new Set(["idle", "listening", "thinking", "speaking", "error", "event"]);' in orb
    assert "BeaconCompanionOrb" in orb
    # Phase G adds listening and speaking states to the orb.
    assert "listening" in orb.lower()
    assert "speaking" in orb.lower()


def test_orb_pauses_caps_and_stops_on_unload() -> None:
    orb = ORB_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "visibilitychange" in orb
    assert "document.hidden" in orb
    assert "MAX_DPR = 2" in orb
    assert "FPS = 30" in orb
    assert "FRAME_MS = 1000 / FPS" in orb
    assert "Math.min(window.devicePixelRatio || 1, MAX_DPR)" in orb
    assert "requestAnimationFrame" in orb
    assert "cancelAnimationFrame" in orb
    assert "pagehide" in orb
    assert "pageshow" in orb
    assert "stopForUnload" in orb


def test_orb_is_static_under_reduced_motion() -> None:
    orb = ORB_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "prefers-reduced-motion: reduce" in orb
    assert "const canAnimate = () => !disposed && !reduced.matches && !document.hidden;" in orb
    assert "reduced.addEventListener" in orb

    css = STYLE_PATH.read_text(encoding="utf-8")
    rule = re.search(
        r"@media \(prefers-reduced-motion: reduce\)\s*\{(?P<body>.*?)\n\}",
        css,
        flags=re.S,
    )
    assert rule is not None
    # The companion block has its own reduced-motion rule for the orb.
    assert re.search(
        r"@media \(prefers-reduced-motion: reduce\)\s*\{[^}]*\.companion-orb[^}]*\}",
        css,
        flags=re.S,
    )


def test_canvas_unsupported_falls_back_without_orb() -> None:
    orb = ORB_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "typeof canvas.getContext !== \"function\"" in orb
    assert "canvas.getContext(\"2d\")" in orb
    assert "if (!ctx) return null;" in orb

    script = COMPANION_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "window.BeaconCompanionOrb && typeof window.BeaconCompanionOrb.create === \"function\"" in script
    assert "if (!orb) orbCanvas.hidden = true;" in script
    # The text label exists in the template even when the canvas is hidden.
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    assert 'id="companion-orb-label"' in template


def test_page_works_with_orb_script_removed() -> None:
    response = companion_page()
    html = response.text
    without_orb = re.sub(r"\s*<script[^>]*companion-orb\.js[^>]*></script>", "", html)
    assert "companion-orb.js" not in without_orb
    assert "companion.js" in without_orb
    assert 'id="companion-form"' in without_orb
    assert 'id="companion-orb-label"' in without_orb
    assert 'id="companion-status"' in without_orb
    assert 'id="companion-context-panel"' in without_orb
    script = COMPANION_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "window.BeaconCompanionOrb" in script
    assert "if (!orb) orbCanvas.hidden = true;" in script


def test_unavailable_page_starts_in_error_state() -> None:
    response = companion_page(enabled=False)
    html = response.text
    assert 'data-companion-available="false"' in html
    assert 'data-state="error"' in html
    assert ">Error<" in html
    assert "Beacon AI presence: error" in html


def test_companion_orb_dom_test_runs() -> None:
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    if not (PROJECT_ROOT / "node_modules" / "jsdom").exists():
        pytest.skip("run npm install first to enable the jsdom orb test")
    result = subprocess.run(
        ["node", "--test", "tests/companion_orb.test.mjs"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
