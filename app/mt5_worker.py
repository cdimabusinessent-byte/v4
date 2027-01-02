from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import socket
import time
from typing import Any
from uuid import uuid4

from app.config import get_settings
from app.database import WorkerSessionLocal, ensure_database_schema
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5_profiles import Mt5ProfileService, validate_mt5_terminal_path
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenancy import TenantScope
from app.services.tenant_runtime import TenantRuntimeService
from app.domain.strategy.engine import SingleStrategyEngine, StrategyEngine
from app.domain.strategy.signal_engine import SignalEngine
from app.services.strategy_runtime import strategy_parameters_from_settings
from app.services.trading import TradingService

logger = logging.getLogger("beacon.mt5_worker")


async def maybe_refresh_candle_cache(
    db: Any,
    settings: Any,
    trading_service: Any,
    *,
    next_cache_at: float,
    cache_interval: int,
    now: float | None = None,
) -> tuple[Any, float]:
    """Write the shared candle cache when intelligence is on and the timer is due.

    Returns the refresh result (or ``None`` when nothing ran) and the next
    cache time. Extracted from ``run_worker_loop`` so the worker cache path can
    be tested without an MT5 terminal.
    """
    if now is None:
        now = time.monotonic()
    if not (
        bool(getattr(settings, "intelligence_enabled", False))
        and bool(getattr(settings, "intelligence_candle_cache_enabled", True))
        and now >= next_cache_at
    ):
        return None, next_cache_at
    next_cache_at = now + cache_interval
    try:
        from app.services.intelligence.candle_cache import refresh_candle_cache
        from app.services.intelligence.currency_strength import DEFAULT_STRENGTH_SYMBOLS

        from app.config import STRATEGY_TIMEFRAMES

        symbols = list(getattr(settings, "effective_mt5_symbols", []) or [])
        symbols = list(dict.fromkeys([*symbols, *DEFAULT_STRENGTH_SYMBOLS]))
        intervals = list(STRATEGY_TIMEFRAMES)

        written = await refresh_candle_cache(
            db,
            settings,
            trading_service.get_market_candles,
            symbols=symbols,
            intervals=intervals,
        )
        logger.info("Candle cache refreshed: %s/%s pairs", written["stored"], written["pairs"])
        return written, next_cache_at
    except Exception:
        logger.exception("Candle cache refresh failed")
        return None, next_cache_at


async def run_worker_loop(*, tenant_id: str, profile_id: int, worker_id: str | None = None) -> None:
    """Run one process for one tenant/profile; never switch accounts in-process."""
    if not tenant_id.strip() or profile_id <= 0:
        raise ValueError("A tenant ID and positive profile ID are required.")
    base_settings = get_settings()
    ensure_database_schema()
    scope = TenantScope(tenant_id=tenant_id.strip())
    worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:8]}"
    profile_service = Mt5ProfileService(base_settings)
    lease_service = Mt5WorkerLeaseService(base_settings.saas_worker_lease_seconds)

    db = WorkerSessionLocal()
    lease = None
    try:
        lease = lease_service.acquire(db, scope, profile_id, worker_id)
        worker_settings = profile_service.build_worker_settings(db, profile_id, scope)
        # Auto-provision the per-profile terminal folder when a clean template
        # is configured. This is idempotent and never overwrites an existing
        # terminal64.exe.
        if bool(getattr(base_settings, "mt5_terminal_auto_provision", True)):
            try:
                from app.services.mt5_terminal_provisioning import provision_terminal

                prov = provision_terminal(base_settings, tenant_id.strip(), profile_id)
                logger.info("MT5 terminal provisioning for profile %s: %s", profile_id, prov.get("status"))
                if prov.get("status") == "failed":
                    logger.warning("MT5 terminal provisioning failed: %s", prov.get("reason"))
            except Exception:
                logger.exception("MT5 terminal provisioning raised an unexpected error")
        # Fail with a readable message before any job runs. A missing terminal
        # is a machine setup problem, not a trading error.
        _root = (getattr(base_settings, "mt5_terminal_root", "") or "").strip()
        validate_mt5_terminal_path(worker_settings.mt5_terminal_path, terminal_root=_root)
        # Refuse a terminal path shared by another active profile (hosted mode).
        _multi = bool(getattr(base_settings, "saas_multi_tenant", False))
        if _multi or _root:
            from app.models import Mt5Profile as _Mt5Profile
            _others = db.query(_Mt5Profile).filter(_Mt5Profile.is_active.is_(True), _Mt5Profile.id != profile_id).all()
            for _other in _others:
                try:
                    _other_path = profile_service._resolve_terminal_path(
                        _other.terminal_path, tenant_id=_other.tenant_id, profile_id=_other.id
                    )
                except Exception:
                    _other_path = ""
                if _other_path and _other_path == worker_settings.mt5_terminal_path:
                    raise RuntimeError(
                        "MT5 terminal path is shared by another active profile. "
                        "Each active profile needs its own terminal folder."
                    )
        # Record the terminal AutoTrading button state for Administration.
        # A failed read leaves it Unknown and does not stop the worker.
        try:
            await profile_service.refresh_algo_trading_status(db, profile_id, scope)
        except Exception:
            logger.warning(
                "Could not read MT5 terminal info for tenant %s profile %s",
                tenant_id,
                profile_id,
                exc_info=True,
            )
        _profile = profile_service.get_profile(db, profile_id, scope)
        if getattr(_profile, "algo_trading_enabled", None) is False:
            raise RuntimeError(
                "MT5 AutoTrading is off for this profile. Turn on AutoTrading in the terminal and try again."
            )
        # Startup connection check: fail closed on login failure or a wrong
        # account instead of swallowing the error.
        try:
            _factory = getattr(profile_service, "mt5_client_factory", None)
            if _factory is None:
                from app.services.mt5 import Mt5TradingClient
                _factory = Mt5TradingClient
            _client = _factory(worker_settings)
            _account = await _client.get_account_info()
        except Exception as exc:
            raise RuntimeError(
                "MT5 login failed for this profile. Verify the account credentials, "
                "broker server, and terminal path, then try again."
            ) from exc
        _login = _account.get("login") if isinstance(_account, dict) else None
        _server = _account.get("server") if isinstance(_account, dict) else None
        if _login is None or str(_login).strip() != str(_profile.login).strip():
            raise RuntimeError(
                "MT5 terminal connected to the wrong account: expected login "
                f"{_profile.login}, got {_login!r}."
            )
        if _server is None or str(_server).strip() != str(_profile.server).strip():
            raise RuntimeError(
                "MT5 terminal connected to the wrong server: expected "
                f"{_profile.server!r}, got {_server!r}."
            )
    except Exception:
        if lease is not None:
            try:
                lease_service.release(db, scope, profile_id, worker_id, lease.fencing_token)
            except Exception:
                logger.exception("Failed to release MT5 worker lease after a startup error")
        raise
    finally:
        db.close()

    execution_service = Mt5ExecutionService(worker_settings)
    trading_service = TradingService(worker_settings)
    runtime_service = TenantRuntimeService()
    poll_seconds = max(1, int(base_settings.mt5_worker_poll_seconds))
    cache_interval = max(60, int(getattr(base_settings, "intelligence_candle_cache_interval_seconds", 240) or 240))
    next_cache_at = 0.0
    current_settings = worker_settings
    try:
        while True:
            # Each iteration gets a fresh worker session. Service methods use
            # tenant_transaction(), and the session hook reapplies the GUC after
            # every commit so no operation can run without a tenant scope.
            db = WorkerSessionLocal()
            try:
                lease = lease_service.heartbeat(db, scope, profile_id, worker_id, lease.fencing_token)
                # Hot-reload profile signal settings so engine/mode changes do
                # not require a worker restart.
                try:
                    refreshed = profile_service.build_worker_settings(db, profile_id, scope)
                except Exception:
                    logger.exception("Failed to refresh worker settings; keeping previous settings")
                    refreshed = current_settings
                if refreshed is not current_settings and (
                    getattr(refreshed, "signal_engine_key", None) != getattr(current_settings, "signal_engine_key", None)
                    or getattr(refreshed, "strategy_execution_mode", None) != getattr(current_settings, "strategy_execution_mode", None)
                    or getattr(refreshed, "strategy_config_id", None) != getattr(current_settings, "strategy_config_id", None)
                    or getattr(refreshed, "strategy_config_track", "") != getattr(current_settings, "strategy_config_track", "")
                    or getattr(refreshed, "strategy_parameters_json", "{}") != getattr(current_settings, "strategy_parameters_json", "{}")
                    or getattr(refreshed, "enabled_strategies", "") != getattr(current_settings, "enabled_strategies", "")
                    or getattr(refreshed, "auto_trading_enabled", None) != getattr(current_settings, "auto_trading_enabled", None)
                    or getattr(refreshed, "session_filter_json", None) != getattr(current_settings, "session_filter_json", None)
                ):
                    current_settings = refreshed
                    trading_service.settings = refreshed
                    trading_service.position_management.settings = refreshed
                    execution_service.settings = refreshed
                    execution_service.position_management.settings = refreshed
                    _engine_key = str(getattr(refreshed, "signal_engine_key", "v2") or "v2").strip().lower()
                    _min_conf = 0.45
                    if _engine_key == "rsi":
                        _min_conf = float(getattr(refreshed, "signal_min_confidence_rsi", 0.45) or 0.45)
                    elif _engine_key == "ema":
                        _min_conf = float(getattr(refreshed, "signal_min_confidence_ema", 0.45) or 0.45)
                    elif _engine_key == "beacon_v3":
                        _min_conf = float(getattr(refreshed, "signal_min_confidence_rsi", 0.45) or 0.45)
                    else:
                        _min_conf = float(getattr(refreshed, "signal_min_confidence_v2", 0.45) or 0.45)
                    trading_service.signal_engine = SignalEngine(
                        model_path=refreshed.signal_model_path, engine_key=_engine_key, min_confidence=_min_conf
                    )
                    _mode = str(getattr(refreshed, "strategy_execution_mode", "all")).lower()
                    _parameters = strategy_parameters_from_settings(refreshed)
                    if _mode == "single":
                        trading_service.strategy_engine = SingleStrategyEngine(refreshed, strategy_parameters=_parameters)
                    else:
                        trading_service.strategy_engine = StrategyEngine(refreshed, strategy_parameters=_parameters)
                    if _mode == "single":
                        chosen = str(getattr(refreshed, "single_strategy_name", "") or "").strip()
                        names = list(getattr(trading_service.strategy_engine, "active_strategy_names", []) or [])
                        if not chosen and names:
                            chosen = names[0]
                        if chosen:
                            trading_service.strategy_engine.apply_governance([chosen])
                    logger.info("Hot-reloaded worker signal settings: engine=%s mode=%s", _engine_key, getattr(refreshed, "strategy_execution_mode", None))
                worker_settings = current_settings
                # Sync saved pair selection from the tenant runtime state so
                # SET_PAIRS commands take effect without a worker restart.
                try:
                    from app.models import TenantRuntimeState as _TRS

                    _state = db.get(_TRS, scope.tenant_id)
                    if _state is not None:
                        _symbols = json.loads(_state.selected_symbols_json or "[]")
                        if _symbols and hasattr(trading_service, "set_selected_execution_symbols"):
                            try:
                                trading_service.set_selected_execution_symbols(_symbols)
                            except Exception:
                                logger.exception("Failed to sync selected execution symbols")
                except Exception:
                    logger.exception("Failed to read tenant runtime state for symbol sync")
                await runtime_service.process_next(db, scope, trading_service)
                try:
                    await execution_service.process_next_job(
                        db,
                        runtime_settings=worker_settings,
                        profile_service=profile_service,
                        scope=scope,
                        profile_id=profile_id,
                        worker_id=worker_id,
                        fencing_token=lease.fencing_token,
                    )
                except Exception:
                    logger.exception(
                        "MT5 worker %s failed while processing a job for tenant %s profile %s",
                        worker_id,
                        tenant_id,
                        profile_id,
                    )
                # Write the shared candle cache. The web process reads it, so
                # the intelligence analysis needs no broker session of its own.
                written, next_cache_at = await maybe_refresh_candle_cache(
                    db,
                    current_settings,
                    trading_service,
                    next_cache_at=next_cache_at,
                    cache_interval=cache_interval,
                )
            finally:
                db.close()
            await asyncio.sleep(poll_seconds)
    finally:
        db = WorkerSessionLocal()
        try:
            lease_service.release(db, scope, profile_id, worker_id, lease.fencing_token)
        except Exception:
            logger.exception("Failed to release MT5 worker lease for %s/%s", tenant_id, profile_id)
        finally:
            db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Beacon isolated MT5 account worker")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--profile-id", required=True, type=int)
    parser.add_argument("--worker-id")
    args = parser.parse_args()
    asyncio.run(run_worker_loop(tenant_id=args.tenant_id, profile_id=args.profile_id, worker_id=args.worker_id))


if __name__ == "__main__":
    main()
