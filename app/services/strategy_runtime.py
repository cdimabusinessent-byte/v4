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
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import strategy_catalog_names
from app.models import StrategyConfig
from app.services.entitlements import (
    PlanRequired,
    SubscriptionInactive,
    require_user_live_strategy,
)
from app.services.tenancy import (
    MT5_TRADE_MODE_DEMO,
    MT5_TRADE_MODE_REAL,
    TenantScope,
    record_tenant_audit,
    set_database_tenant,
)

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


def strategy_parameters_from_settings(settings: Any) -> dict[str, Any]:
    """Read the per-strategy parameters stored in runtime settings."""
    raw = str(getattr(settings, "strategy_parameters_json", "{}") or "{}")
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def get_profile_user_live_config(
    db: Session,
    tenant_id: str,
    profile_id: int,
    *,
    active_only: bool = False,
) -> StrategyConfig | None:
    """Return a user live config bound to one profile (newest first)."""
    set_database_tenant(db, tenant_id)
    statement = select(StrategyConfig).where(
        StrategyConfig.tenant_id == tenant_id,
        StrategyConfig.track == StrategyConfig.TRACK_USER_LIVE,
        StrategyConfig.mt5_profile_id == profile_id,
    )
    if active_only:
        statement = statement.where(StrategyConfig.status == StrategyConfig.STATUS_ACTIVE)
    statement = statement.order_by(StrategyConfig.id.desc()).limit(1)
    return db.scalar(statement)


def profile_live_runtime_update(db: Session, tenant_id: str, profile_id: int) -> dict[str, Any]:
    """Runtime update for one profile's live path.

    The active user live config wins when it is bound to this profile.
    Otherwise the active Beacon default is used. If the profile has a bound
    user live config that is inactive (turned off, downgraded, or halted),
    that config stays in force so the order gate refuses the next order.
    There is no silent fallback to the Beacon default.
    """
    active = get_profile_user_live_config(db, tenant_id, profile_id, active_only=True)
    if active is not None:
        return runtime_update_for_config(active)
    bound = get_profile_user_live_config(db, tenant_id, profile_id)
    if bound is not None:
        return runtime_update_for_config(bound)
    return live_runtime_update(db, tenant_id)


def halt_user_live_config(
    db: Session,
    scope: TenantScope,
    config_id: int,
    *,
    reason: str,
    trigger: str = "order_gate",
    details: dict[str, Any] | None = None,
) -> bool:
    """Turn a user live config off after a failed live order gate.

    Writes one deactivation audit event with the gate trigger. Commits.
    """
    set_database_tenant(db, scope.tenant_id)
    config = db.scalar(
        select(StrategyConfig).where(
            StrategyConfig.id == int(config_id),
            StrategyConfig.tenant_id == scope.tenant_id,
            StrategyConfig.track == StrategyConfig.TRACK_USER_LIVE,
        )
    )
    if config is None or config.status != StrategyConfig.STATUS_ACTIVE:
        return False
    clean_reason = str(reason or "order_gate_failed").strip()[:255] or "order_gate_failed"
    config.status = StrategyConfig.STATUS_INACTIVE
    config.live_disabled_reason = clean_reason
    config.updated_at = datetime.now(UTC)
    db.add(config)
    record_tenant_audit(
        db,
        scope,
        action="STRATEGY_CONFIG_DEACTIVATED",
        resource_type="STRATEGY_CONFIG",
        resource_id=config.id,
        details={
            "track": StrategyConfig.TRACK_USER_LIVE,
            "mt5_profile_id": config.mt5_profile_id,
            "reason": clean_reason,
            "trigger": trigger,
            **(details or {}),
        },
        commit=False,
    )
    db.commit()
    return True


def user_live_account_error(profile: Any, account: dict[str, Any] | None = None) -> str | None:
    """Check the proven demo or real account facts for a user live order."""
    if profile is None:
        return "An MT5 profile is required for a user live order."
    if getattr(profile, "last_connection_ok", None) is not True:
        return "MT5 profile is not verified. Test the connection again."
    stored_mode = getattr(profile, "verified_trade_mode", None)
    stored_login = getattr(profile, "verified_login", None)
    stored_server = str(getattr(profile, "verified_server", "") or "").strip()
    if stored_mode is None or stored_login is None or not stored_server:
        return "MT5 account kind is not proven. Test the profile connection again."
    if int(stored_mode) not in (MT5_TRADE_MODE_DEMO, MT5_TRADE_MODE_REAL):
        return "User live strategies allow demo or real accounts only."
    if int(stored_login) != int(profile.login) or stored_server != str(profile.server or "").strip():
        return "The verified MT5 account does not match this profile."
    if account is not None:
        mode = account.get("trade_mode")
        login = account.get("login")
        server = account.get("server")
        if mode is None or login is None or not server:
            return "The MT5 account kind could not be proven before the order."
        try:
            mode_number = int(mode)
        except (TypeError, ValueError):
            return "The MT5 account kind could not be proven before the order."
        if mode_number not in (MT5_TRADE_MODE_DEMO, MT5_TRADE_MODE_REAL):
            return "User live strategies allow demo or real accounts only."
        if int(login) != int(profile.login) or str(server).strip() != str(profile.server or "").strip():
            return "The MT5 account login or server does not match this profile."
    return None


def enforce_user_live_order_gate(
    db: Session,
    scope: TenantScope,
    profile: Any,
    config_id: int | None,
    *,
    config_track: str = "",
    fresh_account: dict[str, Any] | None = None,
) -> str | None:
    """Re-check the plan and account gate before a live entry order sends.

    Callers run this for BUY entries only. Position-closing exits (SELL,
    CLOSE_LONG, AMEND_PROTECTION) must not be blocked. Returns None when the
    order may send. Returns a refusal reason when the order must be refused.
    A user live config that fails the gate is halted and audited so the next
    order is refused too. Beacon default configs are not gated here.
    """
    track = str(config_track or "").strip().lower()
    if config_id is None and track != StrategyConfig.TRACK_USER_LIVE:
        return None
    set_database_tenant(db, scope.tenant_id)
    config = None
    if config_id is not None:
        config = db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.id == int(config_id),
                StrategyConfig.tenant_id == scope.tenant_id,
            )
        )
    is_user_live = track == StrategyConfig.TRACK_USER_LIVE or (
        config is not None and config.track == StrategyConfig.TRACK_USER_LIVE
    )
    if not is_user_live:
        return None

    reason: str | None = None
    if config is None:
        reason = "User live strategy config was not found."
    elif config.status != StrategyConfig.STATUS_ACTIVE:
        reason = f"User live strategy config '{config.name}' is not active."
    elif profile is None:
        reason = "An MT5 profile is required for a user live order."
    elif config.mt5_profile_id != profile.id:
        reason = "User live strategy config is bound to another MT5 profile."
    else:
        try:
            require_user_live_strategy(db, scope)
        except (PlanRequired, SubscriptionInactive) as exc:
            reason = f"Plan gate refused user live order: {exc}"
        else:
            account_error = user_live_account_error(profile, fresh_account)
            if account_error:
                reason = f"Account check refused user live order: {account_error}"
    if reason is None:
        return None
    if config is not None and config.track == StrategyConfig.TRACK_USER_LIVE:
        halt_user_live_config(db, scope, config.id, reason=reason, trigger="order_gate")
    return reason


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
