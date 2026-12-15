"""Cache version helper: refresh on change, missing-file recovery, ../ refusal.

These tests use a temp static folder. They never touch the real scripts.
The last test scans every template file: a plain script or style
address must fail the suite.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import app.services.static_assets as assets

_TEMPLATE_ROOT = Path(__file__).resolve().parents[1] / "app" / "templates"
# Every template file is scanned by default. Only offline.html is out:
# it is served as a raw file by the PWA router, so a template call there
# would show as literal text. Its one style address is plain on purpose.
# The service worker falls back to it only when the network is down.
_EXCLUDED_TEMPLATES = {_TEMPLATE_ROOT / "offline.html"}
_ALL_TEMPLATES = [
    path
    for path in sorted(_TEMPLATE_ROOT.rglob("*.html"))
    if path not in _EXCLUDED_TEMPLATES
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


def test_both_template_setups_have_static_url():
    # Only two setups render pages: dashboard (/ui/*) and pages (public).
    # app/main.py once had a third setup that rendered nothing; it is gone.
    from app.api.dashboard import templates as dashboard_templates
    from app.api.pages import templates as pages_templates

    for templates in (dashboard_templates, pages_templates):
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


def test_all_templates_use_static_url_for_scripts_and_styles():
    # A plain /static/ script or style address can serve a stale cached
    # copy. Every such address in every template must go through
    # static_url(...), which adds the content code. A new template is
    # covered at once; it needs no entry in a list here. Icons and
    # images are not scripts or styles, so plain addresses for them are
    # fine. Only offline.html is out (see _EXCLUDED_TEMPLATES above).
    offenders = _plain_asset_offenders(_ALL_TEMPLATES)
    assert not offenders, (
        "Templates must load scripts and styles via static_url(...). "
        "Plain /static/ addresses found:\n" + "\n".join(offenders)
    )
