"""Trade-management settings (plan point 5): read, validate, save, apply.

The values stay on ``Settings``. A save writes a small JSON file and updates
the running settings object at once. On startup ``apply_saved`` loads the
file, so the saved values survive a restart. An open position keeps the
policy it started with, because ``register_entry`` saves a copy of it.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.config import PROJECT_ROOT
from app.services.position_management import PositionManagementService

logger = logging.getLogger("beacon.trading_settings")

EXIT_PLAN_FIELDS = (
    "use_auto_exit_plan",
    "break_even_r",
    "partial_target_r",
    "partial_fraction",
    "trailing_distance_r",
    "maximum_holding_minutes",
)
EXTRA_FIELDS = ("trailing_mode", "trend_break_exit_enabled")
ALL_FIELDS = EXIT_PLAN_FIELDS + EXTRA_FIELDS


class TradingSettingsError(ValueError):
    """A trade-management settings request cannot be saved."""


def settings_path(settings: Any) -> Path:
    configured = str(getattr(settings, "trading_settings_path", "") or "").strip()
    return Path(configured) if configured else PROJECT_ROOT / "trading_settings.json"


def current_payload(settings: Any) -> dict[str, Any]:
    defaults = {
        "use_auto_exit_plan": True,
        "break_even_r": 1.0,
        "partial_target_r": 2.0,
        "partial_fraction": 0.5,
        "trailing_distance_r": 1.0,
        "maximum_holding_minutes": 1440,
        "trailing_mode": "r",
        "trend_break_exit_enabled": False,
    }
    return {
        "use_auto_exit_plan": bool(
            getattr(settings, "use_auto_exit_plan", defaults["use_auto_exit_plan"])
        ),
        "break_even_r": float(getattr(settings, "break_even_r", defaults["break_even_r"])),
        "partial_target_r": float(getattr(settings, "partial_target_r", defaults["partial_target_r"])),
        "partial_fraction": float(getattr(settings, "partial_fraction", defaults["partial_fraction"])),
        "trailing_distance_r": float(getattr(settings, "trailing_distance_r", defaults["trailing_distance_r"])),
        "maximum_holding_minutes": int(
            float(getattr(settings, "maximum_holding_minutes", defaults["maximum_holding_minutes"]))
        ),
        "trailing_mode": str(getattr(settings, "trailing_mode", defaults["trailing_mode"]) or "r").lower(),
        "trend_break_exit_enabled": bool(
            getattr(settings, "trend_break_exit_enabled", defaults["trend_break_exit_enabled"])
        ),
    }


def validate_payload(payload: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    """Merge payload over base and check every rule. Raise TradingSettingsError."""
    if not isinstance(payload, dict):
        raise TradingSettingsError("Settings must be a JSON object.")
    merged = dict(base)
    for key in ALL_FIELDS:
        if key in payload:
            merged[key] = payload[key]
    try:
        merged["use_auto_exit_plan"] = bool(merged["use_auto_exit_plan"])
        merged["break_even_r"] = float(merged["break_even_r"])
        merged["partial_target_r"] = float(merged["partial_target_r"])
        merged["partial_fraction"] = float(merged["partial_fraction"])
        merged["trailing_distance_r"] = float(merged["trailing_distance_r"])
        merged["maximum_holding_minutes"] = int(float(merged["maximum_holding_minutes"]))
        merged["trailing_mode"] = str(merged["trailing_mode"] or "r").strip().lower()
        merged["trend_break_exit_enabled"] = bool(merged["trend_break_exit_enabled"])
    except (TypeError, ValueError) as exc:
        raise TradingSettingsError("Each value must be a number or a yes/no choice.") from exc
    if merged["trailing_mode"] not in {"r", "atr"}:
        raise TradingSettingsError("Trailing mode must be r or atr.")
    try:
        PositionManagementService(SimpleNamespace(**merged)).exit_policy()
    except ValueError as exc:
        raise TradingSettingsError(str(exc)) from exc
    return merged


def apply_payload(settings: Any, payload: dict[str, Any]) -> None:
    for key in ALL_FIELDS:
        if key in payload:
            setattr(settings, key, payload[key])


def save_payload(settings: Any, payload: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    merged = validate_payload(payload, current_payload(settings))
    target = path or settings_path(settings)
    temporary = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(merged, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise TradingSettingsError("Could not write the settings file.") from exc
    apply_payload(settings, merged)
    return merged


def apply_saved(settings: Any, path: Path | None = None) -> dict[str, Any] | None:
    """Load saved values on startup. A bad or missing file is ignored."""
    target = path or settings_path(settings)
    if not target.exists():
        return None
    try:
        stored = json.loads(target.read_text(encoding="utf-8"))
        merged = validate_payload(stored, current_payload(settings))
    except (OSError, ValueError) as exc:
        logger.warning("Saved trade settings were ignored: %s", exc)
        return None
    apply_payload(settings, merged)
    return merged
