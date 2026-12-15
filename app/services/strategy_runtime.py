"""Runtime strategy config lookup (TODO item 14, Step 6).

Two tracks:

* live track - the active ``beacon_default`` config. Its strategy list and
  parameters drive the live order path. Platform strategy governance stays
  on this track only (web startup applies it; see ``app/main.py``).
* paper track - the one active ``user_paper`` config. It holds exactly one
  strategy. It is loaded here so a caller can build a paper-only runtime;
  a paper runtime never becomes a broker order path.

Resolution falls back to ``Settings.enabled_strategies`` when no config row
exists, so local single-user mode keeps working.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import strategy_catalog_names
from app.models import StrategyConfig
from app.services.tenancy import set_database_tenant

RUNTIME_MODE_LIVE = "live"
RUNTIME_MODE_PAPER = "paper"


def _parse_names(config: StrategyConfig) -> list[str]:
    try:
        names = json.loads(config.strategy_names or "[]")
        if not isinstance(names, list):
            return []
        catalog = set(strategy_catalog_names())
        return [str(name) for name in names if str(name) in catalog]
    except ValueError:
        return []


def _parse_parameters(config: StrategyConfig) -> dict[str, Any]:
    try:
        parameters = json.loads(config.parameters_json or "{}")
        return parameters if isinstance(parameters, dict) else {}
    except ValueError:
        return {}


def get_active_config(
    db: Session, tenant_id: str, track: str
) -> StrategyConfig | None:
    """Return the active config for one track and tenant, or None."""
    set_database_tenant(db, tenant_id)
    return db.scalar(
        _active_statement(tenant_id, track)
    )


def _active_statement(tenant_id: str, track: str):
    from sqlalchemy import select

    return select(StrategyConfig).where(
        StrategyConfig.tenant_id == tenant_id,
        StrategyConfig.track == track,
        StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
    )


def runtime_update_for_config(config: StrategyConfig) -> dict[str, Any]:
    """Settings update that makes one config row drive the engine."""
    is_paper = config.track == StrategyConfig.TRACK_USER_PAPER
    return {
        "enabled_strategies": ",".join(_parse_names(config)),
        "strategy_config_id": config.id,
        "strategy_config_track": config.track,
        "strategy_config_name": config.name,
        "strategy_parameters_json": json.dumps(_parse_parameters(config)),
        "strategy_runtime_mode": RUNTIME_MODE_PAPER if is_paper else RUNTIME_MODE_LIVE,
    }


def live_runtime_update(db: Session, tenant_id: str) -> dict[str, Any]:
    """Runtime update for the live (Beacon default) track.

    Falls back to an empty update when no Beacon default row exists, so the
    base settings strategy list stays in force.
    """
    config = get_active_config(db, tenant_id, StrategyConfig.TRACK_BEACON_DEFAULT)
    if config is None:
        return {}
    return runtime_update_for_config(config)


def paper_runtime_update(db: Session, tenant_id: str) -> dict[str, Any] | None:
    """Runtime update for the paper track.

    Returns None when the tenant has no active user paper config. The caller
    must then make no paper trades.
    """
    config = get_active_config(db, tenant_id, StrategyConfig.TRACK_USER_PAPER)
    if config is None:
        return None
    return runtime_update_for_config(config)


def apply_config_to_engine(engine: Any, config: StrategyConfig | None) -> None:
    """Rebuild one engine's modules from a config row (parameters included)."""
    if config is None:
        return
    names = _parse_names(config)
    if not names:
        # A broken stored list must not kill the process; the paper track
        # simply makes no trades because its strategy list is empty.
        engine.apply_strategy_parameters({})
        return
    engine.settings.enabled_strategies = ",".join(names)
    engine.apply_strategy_parameters(_parse_parameters(config))
