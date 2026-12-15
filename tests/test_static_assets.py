"""Cache version helper: refresh on change, missing-file recovery, ../ refusal.

These tests use a temp static folder. They never touch the real scripts.
The last tests scan the signed-in and public templates: a plain script
or style address must fail the suite.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import app.services.static_assets as assets

_TEMPLATE_ROOT = Path(__file__).resolve().parents[1] / "app" / "templates"
_SIGNED_IN_TEMPLATES = [
    _TEMPLATE_ROOT / "base.html",
    *_TEMPLATE_ROOT.glob("pages/*.html"),
]
# Public pages rendered through a template setup that has static_url.
# offline.html is not here: it is served as a raw file by the PWA router,
# so a template call there would show as literal text. Its one style
# address is plain on purpose. The service worker falls back to it only
# when the network is down.
_PUBLIC_TEMPLATES = [
    *sorted(_TEMPLATE_ROOT.glob("marketing/*.html")),
    _TEMPLATE_ROOT / "login.html",
    _TEMPLATE_ROOT / "register.html",
    _TEMPLATE_ROOT / "pricing.html",
    _TEMPLATE_ROOT / "legal.html",
    _TEMPLATE_ROOT / "invite.html",
]
_PLAIN_ASSET = re.compile(r'(?:src|href)="/static/[^"]+?\.(?:js|css)(?:["?])')


def _use_tmp_root(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "static"
    (root / "js").mkdir(parents=True)
    monkeypatch.setattr(assets, "_STATIC_ROOT", root)
    monkeypatch.setattr(assets, "_cache", {})
    return root


def test_version_refreshes_when_file_changes(tmp_path, monkeypatch):
    root = _use_tmp_root(tmp_path, monkeypatch)
    target = root / "js" / "probe.js"
    target.write_text("first version\n", encoding="utf-8")

    first = assets.static_version("js/probe.js")
    assert first != "missing"
    assert assets.static_version("js/probe.js") == first

    # Content change refreshes the code, no restart needed.
    target.write_text("second version, longer\n", encoding="utf-8")
    second = assets.static_version("js/probe.js")
    assert second != first

    # A change with the same size also refreshes (change-time check).
    time.sleep(0.02)
    target.write_text("second version, longer\n", encoding="utf-8")
    before = assets.static_version("js/probe.js")
    assert before == second
    stamp = target.stat()
    Path(target).write_text("SECOND VERSION, LONGER\n", encoding="utf-8")
    import os

    os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000))
    third = assets.static_version("js/probe.js")
    assert third != before


def test_missing_file_recovers_when_it_appears(tmp_path, monkeypatch):
    root = _use_tmp_root(tmp_path, monkeypatch)

    assert assets.static_version("js/ghost.js") == "missing"
    assert assets.static_url("js/ghost.js") == "/static/js/ghost.js?v=missing"

    target = root / "js" / "ghost.js"
    target.write_text("now I exist\n", encoding="utf-8")

    healed = assets.static_version("js/ghost.js")
    assert healed != "missing"
    assert assets.static_url("js/ghost.js") == f"/static/js/ghost.js?v={healed}"


def test_dotdot_paths_are_refused(tmp_path, monkeypatch):
    _use_tmp_root(tmp_path, monkeypatch)

    for bad in ("../config.py", "js/../secret.js", "..\\secret.js", "/../etc/passwd"):
        assert assets.static_version(bad) == "missing"
        assert assets.static_url(bad) == "/static/"

    # A normal nested path still works.
    (assets._STATIC_ROOT / "js" / "ok.js").write_text("ok\n", encoding="utf-8")
    assert assets.static_version("js/ok.js") != "missing"
    assert assets.static_url("js/ok.js").startswith("/static/js/ok.js?v=")


def test_all_three_template_setups_have_static_url():
    from app.api.dashboard import templates as dashboard_templates
    from app.api.pages import templates as pages_templates
    from app.main import templates as main_templates

    for templates in (dashboard_templates, pages_templates, main_templates):
        assert "static_url" in templates.env.globals
        assert callable(templates.env.globals["static_url"])


def _plain_asset_offenders(paths) -> list[str]:
    offenders: list[str] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for match in _PLAIN_ASSET.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(_TEMPLATE_ROOT)}:{line}: {match.group(0)}")
    return offenders


def test_signed_in_templates_use_static_url_for_scripts_and_styles():
    # A plain /static/ script or style address can serve a stale cached
    # copy. Every such address in a signed-in template must go through
    # static_url(...), which adds the content code. Icons and images
    # are not scripts or styles, so plain addresses for them are fine.
    offenders = _plain_asset_offenders(_SIGNED_IN_TEMPLATES)
    assert not offenders, (
        "Signed-in templates must load scripts and styles via static_url(...). "
        "Plain /static/ addresses found:\n" + "\n".join(offenders)
    )


def test_public_templates_use_static_url_for_scripts_and_styles():
    # Same rule for the public pages: marketing base, home, footer,
    # login, register, pricing, legal and invite templates. The home
    # page and the pricing page extend the marketing base, so their
    # style and script addresses live there. Icons stay plain.
    offenders = _plain_asset_offenders(_PUBLIC_TEMPLATES)
    assert not offenders, (
        "Public templates must load scripts and styles via static_url(...). "
        "Plain /static/ addresses found:\n" + "\n".join(offenders)
    )
