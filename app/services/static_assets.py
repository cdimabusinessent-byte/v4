"""Template helper for static asset cache versions.

The version is a short hash of the file contents. When the file changes,
the version changes. The browser then fetches the new copy instead of
running an old cached one. No manual version tag to remember.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "static"
_cache: dict[str, str] = {}


def static_version(path: str) -> str:
    """Return a content hash for a file under app/static/.

    ``path`` is the path after /static/, for example "js/login.js".
    A missing file returns "missing" so the page still loads.
    """
    key = path.strip().lstrip("/")
    if key in _cache:
        return _cache[key]
    try:
        data = (_STATIC_ROOT / key).read_bytes()
        version = hashlib.sha256(data).hexdigest()[:12]
    except OSError:
        version = "missing"
    _cache[key] = version
    return version


def static_url(path: str) -> str:
    """Return the /static/ URL for ``path`` with its content version."""
    key = path.strip().lstrip("/")
    return f"/static/{key}?v={static_version(key)}"


def install_static_helpers(templates: Jinja2Templates) -> None:
    """Make ``static_url`` available in every template that uses this env."""
    templates.env.globals["static_url"] = static_url
