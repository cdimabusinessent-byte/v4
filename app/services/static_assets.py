"""Template helper for static asset cache versions.

The version is a short hash of the file contents. When the file changes,
the version changes. The browser then fetches the new copy instead of
running an old cached one. No manual version tag to remember.

The hash is cached only while the file stays the same. Each call checks
the file size and its last-change time. If either changed, the file is
read again and the hash is rebuilt. So a changed script gets a new
address at once, with no server restart. A missing file is not cached:
once it appears, the next call finds it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "static"
_cache: dict[str, tuple[int, int, str]] = {}


def _safe_key(path: str) -> str:
    """Return a clean path that stays inside app/static/, or "" if it escapes."""
    # Treat a backslash as a separator too: on Windows a path like
    # "..\\secret" would escape without this check.
    key = path.strip().replace(chr(92), "/").lstrip("/")
    parts = [part for part in key.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return ""
    return "/".join(parts)


def static_version(path: str) -> str:
    """Return a content hash for a file under app/static/.

    ``path`` is the path after /static/, for example "js/login.js".
    A missing file returns "missing" so the page still loads. The
    missing result is not cached, so the version heals by itself once
    the file exists. A file change (size or last-change time) triggers
    a fresh read and hash on the next call, no restart needed.
    """
    key = _safe_key(path)
    if not key:
        return "missing"
    target = _STATIC_ROOT / key
    try:
        stat = target.stat()
    except OSError:
        _cache.pop(key, None)
        return "missing"
    stamp = (stat.st_size, stat.st_mtime_ns)
    cached = _cache.get(key)
    if cached is not None and cached[0] == stamp[0] and cached[1] == stamp[1]:
        return cached[2]
    try:
        data = target.read_bytes()
    except OSError:
        _cache.pop(key, None)
        return "missing"
    version = hashlib.sha256(data).hexdigest()[:12]
    _cache[key] = (stamp[0], stamp[1], version)
    return version


def static_url(path: str) -> str:
    """Return the /static/ URL for ``path`` with its content version."""
    key = _safe_key(path)
    if not key:
        return "/static/"
    return f"/static/{key}?v={static_version(key)}"


def install_static_helpers(templates: Jinja2Templates) -> None:
    """Make ``static_url`` available in every template that uses this env."""
    templates.env.globals["static_url"] = static_url
