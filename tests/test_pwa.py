"""PWA Phase A: manifest, root service worker, offline page, icons and headers."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

STATIC = Path("app/static")


def _client() -> TestClient:
    app = create_app()
    app.state.settings = Settings(environment="development", database_url="sqlite:///:memory:")
    return TestClient(app)


def test_manifest_is_valid_and_references_existing_icons() -> None:
    response = _client().get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    assert response.headers["cache-control"] == "public, max-age=3600"
    manifest = response.json()
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for icon in manifest["icons"]:
        assert (STATIC / icon["src"].removeprefix("/static/")).is_file(), icon["src"]


def test_service_worker_is_served_from_the_root_scope() -> None:
    response = _client().get("/sw.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    assert response.headers["service-worker-allowed"] == "/"
    assert response.headers["cache-control"] == "no-cache"
    assert "beacon-static-v4" in response.text
    # Push wake-ups fetch a generic list; the worker shows a notification.
    assert 'addEventListener("push"' in response.text
    assert "showNotification" in response.text
    assert "/api/push/pending" in response.text
    assert "/api/" in response.text
    # Static assets use network-first so a deployed CSS change is never stale.
    assert "Network first so deployed CSS" in response.text


def test_offline_page_is_public() -> None:
    response = _client().get("/offline")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "No connection" in response.text


def test_offline_and_session_banners_are_wired() -> None:
    client = _client()
    script = client.get("/static/js/connection.js")
    assert script.status_code == 200
    assert "beacon:session-expired" in script.text
    assert "data-net-retry" in script.text
    markup = Path("app/templates/base.html").read_text(encoding="utf-8")
    assert 'id="net-banner"' in markup
    assert 'id="session-banner"' in markup


def test_reconnect_recheck_uses_a_safe_get() -> None:
    script = _client().get("/static/js/connection.js")
    assert script.status_code == 200
    # The reconnect re-check re-reads the page and touches only marked nodes.
    assert "async function recheckPage()" in script.text
    assert "DOMParser" in script.text
    assert "is-refreshed" in script.text
    assert "\"online\", () =>" in script.text
    assert "function refreshTables(fresh)" in script.text
    assert "BeaconTables" in script.text
    markup = Path("app/templates/base.html").read_text(encoding="utf-8")
    assert 'data-recheck="status-badges"' in markup
    assert 'data-recheck="safety-banner"' in markup
    assert 'id="data-freshness"' in markup
    # Fresh rows need card labels and the filter text the operator typed.
    tables = Path("app/static/js/tables.js").read_text(encoding="utf-8")
    assert "window.BeaconTables = { refresh }" in tables
    assert "applyFilter" in tables
    home = Path("app/templates/pages/command_center.html").read_text(encoding="utf-8")
    assert 'data-recheck="last-run"' in home
    assert 'data-recheck="managed-positions"' in home
    # Positions and Risk expose their live values to the same re-check.
    for page in ("positions_execution", "portfolio_risk"):
        text = Path(f"app/templates/pages/{page}.html").read_text(encoding="utf-8")
        assert 'data-recheck="' in text, page


def test_security_headers_and_cache_policy() -> None:
    client = _client()
    page = client.get("/login")
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "strict-origin-when-cross-origin"

    asset = client.get("/static/css/tokens.css")
    assert asset.status_code == 200
    # Stable asset URLs must revalidate so a deploy is not hidden by a stale cache.
    assert asset.headers["cache-control"] == "no-cache"


def test_pages_declare_the_manifest_and_app_meta() -> None:
    page = _client().get("/login")
    assert 'rel="manifest"' in page.text
    assert '/manifest.webmanifest' in page.text
    assert 'name="apple-mobile-web-app-capable"' in page.text
