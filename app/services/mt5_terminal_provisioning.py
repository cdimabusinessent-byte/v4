"""Provision per-profile MT5 terminal folders on a Windows host.

A profile's terminal folder is ``MT5_TERMINAL_ROOT/<tenant_id>/profile-<profile_id>``.
This module copies a clean MetaTrader 5 install (the template) into that
folder, sets ``AllowLiveTrading=1`` in ``config/common.ini``, and reports
what happened. It never copies a logged-in terminal folder; the template
must be a clean install.

Provisioning is best-effort and idempotent: a folder that already contains
``terminal64.exe`` is left alone. Login and the AutoTrading button are not
toggled here; those remain one-time manual steps in the terminal UI.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

logger = logging.getLogger("beacon.mt5_provisioning")


def terminal_folder_path(settings: Any, tenant_id: str, profile_id: int) -> Path:
    root = (getattr(settings, "mt5_terminal_root", "") or "").strip()
    if not root:
        raise RuntimeError("MT5_TERMINAL_ROOT is not set; cannot provision a terminal folder.")
    return Path(root) / str(tenant_id).strip() / f"profile-{int(profile_id)}"


def is_provisioned(settings: Any, tenant_id: str, profile_id: int) -> bool:
    root = (getattr(settings, "mt5_terminal_root", "") or "").strip()
    if not root:
        return False
    folder = terminal_folder_path(settings, tenant_id, profile_id)
    return (folder / "terminal64.exe").is_file()


def _template_path(settings: Any) -> Path | None:
    raw = (getattr(settings, "mt5_terminal_template", "") or "").strip()
    if not raw:
        return None
    return Path(raw)


def _ensure_common_ini_allow_live_trading(folder: Path) -> None:
    config_dir = folder / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    ini_path = config_dir / "common.ini"

    lines: list[str] = []
    if ini_path.exists():
        try:
            lines = ini_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []

    # Find or create the [Experts] section.
    section_index = None
    for i, line in enumerate(lines):
        if line.strip().lower() == "[experts]":
            section_index = i
            break

    if section_index is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.append("[Experts]")
        lines.append("AllowLiveTrading=1")
        ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return

    # Find the end of the [Experts] section (next section header or EOF).
    end = len(lines)
    for j in range(section_index + 1, len(lines)):
        stripped = lines[j].strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            end = j
            break

    # Look for an existing AllowLiveTrading key in that range.
    key_index = None
    for j in range(section_index + 1, end):
        if lines[j].split("=", 1)[0].strip().lower() == "allowlivetrading":
            key_index = j
            break

    if key_index is not None:
        lines[key_index] = "AllowLiveTrading=1"
    else:
        lines.insert(section_index + 1, "AllowLiveTrading=1")

    ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def provision_terminal(
    settings: Any,
    tenant_id: str,
    profile_id: int,
    *,
    template_path: str | None = None,
) -> dict[str, Any]:
    """Provision the terminal folder for one profile. Returns a status dict."""
    root = (getattr(settings, "mt5_terminal_root", "") or "").strip()
    if not root:
        return {
            "status": "skipped",
            "reason": "MT5_TERMINAL_ROOT is not set; provision manually.",
            "path": "",
            "folder": "",
        }
    folder = terminal_folder_path(settings, tenant_id, profile_id)
    exe = folder / "terminal64.exe"

    if exe.is_file():
        # Already provisioned; just make sure common.ini is set.
        try:
            _ensure_common_ini_allow_live_trading(folder)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Could not update common.ini for %s: %s", folder, exc)
        return {"status": "already", "path": str(exe), "folder": str(folder)}

    template = Path(template_path).expanduser() if template_path else _template_path(settings)
    if template is None:
        return {
            "status": "skipped",
            "reason": "MT5_TERMINAL_TEMPLATE is not set; provision manually.",
            "path": str(exe),
            "folder": str(folder),
        }
    if not template.is_dir():
        return {
            "status": "failed",
            "reason": f"Template folder does not exist: {template}",
            "path": str(exe),
            "folder": str(folder),
        }
    if not (template / "terminal64.exe").is_file():
        return {
            "status": "failed",
            "reason": f"Template has no terminal64.exe: {template}",
            "path": str(exe),
            "folder": str(folder),
        }

    folder.mkdir(parents=True, exist_ok=True)
    try:
        # Copy the whole clean install. dirs_exist_ok lets a partial folder
        # be completed on a retry.
        shutil.copytree(template, folder, dirs_exist_ok=True)
    except Exception as exc:
        return {
            "status": "failed",
            "reason": f"Copy failed: {exc}",
            "path": str(exe),
            "folder": str(folder),
        }

    if not exe.is_file():
        return {
            "status": "failed",
            "reason": "Copy finished but terminal64.exe is missing.",
            "path": str(exe),
            "folder": str(folder),
        }

    try:
        _ensure_common_ini_allow_live_trading(folder)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not update common.ini for %s: %s", folder, exc)

    logger.info("Provisioned MT5 terminal folder %s from template %s", folder, template)
    return {"status": "provisioned", "path": str(exe), "folder": str(folder), "template": str(template)}


def provision_all_for_host(
    settings: Any, *, active_only: bool = False
) -> list[dict[str, Any]]:
    """Provision folders for every profile assigned to this host.

    By default this includes inactive profiles too, so a newly created
    profile gets its folder before it is activated. Set active_only=True to
    limit provisioning to active profiles.
    """
    from app.database import WorkerSessionLocal, ensure_database_schema
    from app.models import Mt5Profile

    ensure_database_schema()
    db = WorkerSessionLocal()
    results: list[dict[str, Any]] = []
    try:
        host_id = (getattr(settings, "mt5_worker_host_id", "") or "").strip()
        query = db.query(Mt5Profile)
        if active_only:
            query = query.filter(Mt5Profile.is_active.is_(True))
        profiles = query.all()
        if host_id:
            profiles = [p for p in profiles if getattr(p, "worker_host_id", None) == host_id]
        for profile in profiles:
            try:
                result = provision_terminal(settings, profile.tenant_id, profile.id)
            except Exception as exc:
                result = {"status": "failed", "reason": str(exc), "profile_id": profile.id}
            result.setdefault("profile_id", profile.id)
            result.setdefault("tenant_id", profile.tenant_id)
            results.append(result)
    finally:
        db.close()
    return results
