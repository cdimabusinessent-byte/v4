from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import SingleStrategyEngine, StrategyEngine, strategy_catalog_names
from app.models import Mt5Profile, TenantEntitlement
from app.schemas import Mt5ProfileCreateRequest, Mt5ProfileUpdateRequest
from app.services.mt5 import Mt5TradingClient
from app.services.strategy_runtime import live_runtime_update, profile_live_runtime_update
from app.services.risk_overrides import RiskOverrideService
from app.services.strategy_configs import StrategyConfigService
from app.services.tenancy import (
    TenantScope,
    record_tenant_audit,
    require_profile_slot,
    require_verified_demo_account,
    set_database_tenant,
    trade_mode_label,
)

logger = logging.getLogger("beacon.mt5_profiles")


def validate_mt5_terminal_path(path: str, *, terminal_root: str | None = None) -> str:
    """Return the terminal path when the file exists, or raise a readable error."""
    resolved = (path or "").strip()
    if not resolved:
        raise RuntimeError(
            "MT5 terminal path is not set. Set MT5_TERMINAL_PATH in .env for this machine."
        )
    if not Path(resolved).exists():
        raise RuntimeError(
            f"MT5 terminal not found at {resolved}. Install MetaTrader 5 on this machine, "
            "log in once, then set MT5_TERMINAL_PATH in .env and start the worker again."
        )
    root = (terminal_root or "").strip()
    if root:
        try:
            if not Path(resolved).resolve().is_relative_to(Path(root).resolve()):
                raise RuntimeError(
                    f"MT5 terminal path {resolved!r} is outside MT5_TERMINAL_ROOT {root!r}."
                )
        except (ValueError, OSError) as exc:
            raise RuntimeError(
                f"MT5 terminal path {resolved!r} is outside MT5_TERMINAL_ROOT {root!r}."
            ) from exc
    return resolved


class Mt5ProfileService:
    def __init__(self, settings: Settings, mt5_client_factory: type[Mt5TradingClient] = Mt5TradingClient):
        self.settings = settings
        self.mt5_client_factory = mt5_client_factory

    @property
    def encryption_ready(self) -> bool:
        try:
            self._get_fernet()
            return True
        except ValueError:
            return False

    def list_profiles(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        statement = select(Mt5Profile).where(Mt5Profile.tenant_id == scope.tenant_id)
        statement = statement.order_by(Mt5Profile.is_active.desc(), Mt5Profile.updated_at.desc(), Mt5Profile.id.desc())
        return [self._serialize_profile(item) for item in db.scalars(statement).all()]

    def get_active_profile(self, db: Session, scope: TenantScope) -> Mt5Profile | None:
        set_database_tenant(db, scope.tenant_id)
        statement = select(Mt5Profile).where(Mt5Profile.tenant_id == scope.tenant_id, Mt5Profile.is_active.is_(True))
        statement = statement.order_by(Mt5Profile.updated_at.desc(), Mt5Profile.id.desc()).limit(1)
        return db.scalar(statement)

    def get_profile(self, db: Session, profile_id: int, scope: TenantScope) -> Mt5Profile:
        set_database_tenant(db, scope.tenant_id)
        profile = db.scalar(select(Mt5Profile).where(Mt5Profile.id == profile_id, Mt5Profile.tenant_id == scope.tenant_id))
        if profile is None:
            raise ValueError("MT5 profile not found.")
        return profile

    def update_signal_settings(
        self,
        db: Session,
        profile_id: int,
        scope: TenantScope,
        signal_engine_key: str | None = None,
        strategy_execution_mode: str | None = None,
        single_strategy_name: str | None = None,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        if signal_engine_key and signal_engine_key.strip().lower() not in {"v2", "rsi", "ema", "beacon_v3"}:
            raise ValueError(f"Unsupported signal engine key: {signal_engine_key!r}.")
        if strategy_execution_mode and strategy_execution_mode.strip().lower() not in {"all", "single"}:
            raise ValueError(f"Unsupported strategy execution mode: {strategy_execution_mode!r}.")
        if single_strategy_name:
            name = single_strategy_name.strip()
            if name not in set(strategy_catalog_names()):
                raise ValueError(f"Unsupported single strategy name: {single_strategy_name!r}.")
        profile = self.get_profile(db, profile_id, scope)
        new_engine = signal_engine_key.strip().lower() if signal_engine_key else None
        new_mode = strategy_execution_mode.strip().lower() if strategy_execution_mode else None
        new_single = single_strategy_name.strip() if single_strategy_name else None
        # Safety gate: switching an active profile to a non-default engine
        # needs explicit confirmation from the operator.
        if profile.is_active and new_engine and new_engine != "v2" and new_engine != profile.signal_engine_key:
            if not confirmed:
                raise ValueError(
                    "Switching an active profile to a non-default signal engine requires confirmation."
                )
        # Store the previous values so the operator can roll back.
        if new_engine and new_engine != profile.signal_engine_key:
            profile.previous_signal_engine_key = profile.signal_engine_key
        if new_mode and new_mode != profile.strategy_execution_mode:
            profile.previous_strategy_execution_mode = profile.strategy_execution_mode
        if new_single and new_single != profile.single_strategy_name:
            profile.previous_single_strategy_name = profile.single_strategy_name if profile.single_strategy_name is not None else ""
        if new_engine:
            profile.signal_engine_key = new_engine
        if new_mode:
            profile.strategy_execution_mode = new_mode
        if new_single:
            profile.single_strategy_name = new_single
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return self._serialize_profile(profile)

    def rollback_signal_settings(self, db: Session, profile_id: int, scope: TenantScope) -> dict[str, Any]:
        profile = self.get_profile(db, profile_id, scope)
        if profile.previous_signal_engine_key is None and profile.previous_strategy_execution_mode is None:
            raise ValueError("No previous signal settings to roll back to.")
        if profile.previous_signal_engine_key is not None:
            profile.signal_engine_key = profile.previous_signal_engine_key
            profile.previous_signal_engine_key = None
        if profile.previous_strategy_execution_mode is not None:
            profile.strategy_execution_mode = profile.previous_strategy_execution_mode
            profile.previous_strategy_execution_mode = None
        if profile.previous_single_strategy_name is not None:
            prev = profile.previous_single_strategy_name
            profile.single_strategy_name = None if prev == "" else prev
            profile.previous_single_strategy_name = None
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return self._serialize_profile(profile)

    def create_profile(self, db: Session, payload: Mt5ProfileCreateRequest, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        fernet = self._get_fernet()
        primary_symbol, normalized_symbols = self._resolve_primary_symbol(payload.primary_symbol, payload.symbols)

        strategy_config_id = self._resolve_profile_strategy_config_id(db, scope, payload.strategy_config_id)

        try:
            require_profile_slot(db, scope)
        except PermissionError as exc:
            raise ValueError(str(exc)) from exc

        if payload.set_active:
            self._deactivate_tenant_profiles(db, scope.tenant_id)

        profile = Mt5Profile(
            tenant_id=scope.tenant_id,
            owner_id=scope.tenant_id,
            label=payload.label.strip(),
            login=int(payload.login),
            password_encrypted=fernet.encrypt(payload.password.encode("utf-8")).decode("utf-8"),
            server=payload.server.strip(),
            terminal_path=(payload.terminal_path or "").strip() or None,
            worker_host_id=(getattr(payload, "worker_host_id", None) or "").strip() or None,
            symbols_csv=",".join(normalized_symbols),
            volume_lots=float(payload.volume_lots),
            is_active=bool(payload.set_active),
            strategy_config_id=strategy_config_id,
        )
        db.add(profile)
        db.commit()
        db.refresh(profile)
        record_tenant_audit(db, scope, action="MT5_PROFILE_CREATED", resource_type="MT5_PROFILE", resource_id=profile.id)
        return self._serialize_profile(profile)

    def update_profile(
        self,
        db: Session,
        profile_id: int,
        scope: TenantScope,
        payload: Mt5ProfileUpdateRequest,
    ) -> dict[str, Any]:
        """Update one saved profile. Omitted fields keep their saved value.

        A new password is encrypted the same way as on create. A blank
        password keeps the saved one. Changing login, password, server or the
        terminal path clears the last validation result and the proven account
        facts, so the account must be tested again before it is trusted.
        """
        profile = self.get_profile(db, profile_id, scope)
        fields = set(getattr(payload, "model_fields_set", set()) or set())
        credential_changed = False
        if "label" in fields and payload.label is not None:
            label = payload.label.strip()
            if not label:
                raise ValueError("Profile label is required.")
            profile.label = label
        if "login" in fields and payload.login is not None:
            profile.login = int(payload.login)
            credential_changed = True
        if "password" in fields and payload.password:
            fernet = self._get_fernet()
            profile.password_encrypted = fernet.encrypt(payload.password.encode("utf-8")).decode("utf-8")
            credential_changed = True
        if "server" in fields and payload.server is not None:
            server = payload.server.strip()
            if not server:
                raise ValueError("Broker server is required.")
            profile.server = server
            credential_changed = True
        if "terminal_path" in fields:
            profile.terminal_path = (payload.terminal_path or "").strip() or None
            credential_changed = True
        if "worker_host_id" in fields:
            profile.worker_host_id = (payload.worker_host_id or "").strip() or None
        if "primary_symbol" in fields or "symbols" in fields:
            current_symbols = (profile.symbols_csv or "").split(",") if profile.symbols_csv else []
            current_primary = next((item.strip() for item in current_symbols if item.strip()), None)
            incoming_primary = (
                payload.primary_symbol if "primary_symbol" in fields else current_primary
            )
            incoming_symbols = (
                list(payload.symbols or []) if "symbols" in fields else current_symbols
            )
            _, normalized_symbols = self._resolve_primary_symbol(incoming_primary, incoming_symbols)
            profile.symbols_csv = ",".join(normalized_symbols)
        if "volume_lots" in fields and payload.volume_lots is not None:
            if float(payload.volume_lots) <= 0:
                raise ValueError("volume_lots must be greater than zero.")
            profile.volume_lots = float(payload.volume_lots)
        if credential_changed:
            profile.last_connection_ok = None
            profile.last_connection_error = None
            profile.last_validated_at = None
            profile.verified_trade_mode = None
            profile.verified_login = None
            profile.verified_server = None
            profile.algo_trading_enabled = None
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        record_tenant_audit(
            db, scope, action="MT5_PROFILE_UPDATED", resource_type="MT5_PROFILE", resource_id=profile.id
        )
        return self._serialize_profile(profile)

    def activate_profile(self, db: Session, profile_id: int, scope: TenantScope) -> dict[str, Any]:
        profile = self.get_profile(db, profile_id, scope)

        self._deactivate_tenant_profiles(db, scope.tenant_id)
        profile.is_active = True
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        record_tenant_audit(db, scope, action="MT5_PROFILE_ACTIVATED", resource_type="MT5_PROFILE", resource_id=profile.id)
        return self._serialize_profile(profile)

    def deactivate_profile(
        self,
        db: Session,
        profile_id: int,
        scope: TenantScope,
        error: str | None = None,
    ) -> dict[str, Any]:
        profile = self.get_profile(db, profile_id, scope)
        profile.is_active = False
        if error is not None:
            profile.last_connection_ok = False
            profile.last_connection_error = error[:255]
            profile.last_validated_at = datetime.now(UTC)
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return self._serialize_profile(profile)

    def delete_profile(self, db: Session, profile_id: int, scope: TenantScope) -> None:
        profile = self.get_profile(db, profile_id, scope)
        if profile.is_active:
            raise ValueError("Cannot delete the active MT5 profile. Activate another profile first.")
        db.delete(profile)
        db.commit()
        record_tenant_audit(db, scope, action="MT5_PROFILE_DELETED", resource_type="MT5_PROFILE", resource_id=profile_id)

    def apply_active_profile(
        self,
        db: Session,
        runtime_settings: Settings | None = None,
        trading_service: Any | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any] | None:
        if scope is None:
            raise ValueError("A tenant scope is required.")
        profile = self.get_active_profile(db, scope)
        if profile is None:
            return None

        target_settings = runtime_settings or self.settings
        update = self._build_runtime_update(profile)
        # Step 6: the live track reads the tenant's active Beacon default
        # config (strategy list + parameters). Governance stays on this path:
        # the web app applies it at startup; worker/preview keep the config
        # list and do not copy user paper configs into the live engine.
        update.update(live_runtime_update(db, profile.tenant_id))
        self._apply_runtime_update(target_settings, update, trading_service=trading_service)
        RiskOverrideService(self.settings).apply_risk_settings(db, scope, profile.id, target_settings)
        return self._serialize_profile(profile)

    async def activate_runtime_profile(
        self,
        db: Session,
        profile_id: int,
        runtime_settings: Settings | None = None,
        trading_service: Any | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        if scope is None:
            raise ValueError("A tenant scope is required.")
        profile = self.get_profile(db, profile_id, scope)
        validation = await self._validate_profile_connection(profile)
        self._persist_validation_result(db, profile, validation)
        if not validation["ok"]:
            raise ValueError(f"MT5 profile connection test failed: {validation['error']}")
        # A blocked demo check above already raised. This read is the
        # stored-facts check, so activation never relies on memory only.
        require_verified_demo_account(
            db,
            profile.tenant_id,
            profile,
            {
                "trade_mode": profile.verified_trade_mode,
                "login": profile.verified_login,
                "server": profile.verified_server,
            },
        )

        # Activation is durable selection only. A dedicated tenant/profile worker
        # consumes it; API processes never switch a shared MT5 runtime.
        return self.activate_profile(db, profile_id, scope)

    async def apply_saved_runtime_profile_if_valid(
        self,
        db: Session,
        runtime_settings: Settings | None = None,
        trading_service: Any | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any] | None:
        if scope is None:
            raise ValueError("A tenant scope is required.")
        profile = self.get_active_profile(db, scope)
        if profile is None:
            return None

        validation = await self._validate_profile_connection(profile)
        try:
            self._persist_validation_result(db, profile, validation)
        except PermissionError as exc:
            self.deactivate_profile(db, profile.id, scope=scope, error=str(exc))
            return None
        if not validation["ok"]:
            self.deactivate_profile(db, profile.id, scope=scope, error=validation["error"])
            return None

        return self.apply_active_profile(
            db,
            runtime_settings=runtime_settings,
            trading_service=trading_service,
            scope=scope,
        )

    async def test_connection(self, payload: Mt5ProfileCreateRequest) -> dict[str, Any]:
        temp_settings = self.settings.model_copy(
            update={
                **self._build_payload_runtime_update(payload),
            }
        )
        client = self.mt5_client_factory(temp_settings)
        try:
            account = await client.get_account_info()
            active_positions = None
            if hasattr(client, "get_active_positions_count"):
                active_positions = await client.get_active_positions_count()
            symbols = await self._fetch_broker_symbols(client)
            return {
                "ok": True,
                "account": {
                    "equity": float(account.get("equity") or 0.0),
                    "balance": float(account.get("balance") or 0.0),
                    "trade_mode": account.get("trade_mode"),
                    "trade_mode_label": trade_mode_label(
                        int(account["trade_mode"]) if account.get("trade_mode") is not None else None
                    ),
                    "login": account.get("login"),
                    "server": account.get("server"),
                },
                "active_positions": active_positions,
                "symbols": symbols,
                "algo_trading_enabled": await self._fetch_algo_trading_status(client),
                "server": payload.server.strip(),
                "login": int(payload.login),
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": self._safe_connection_error(exc),
                "server": payload.server.strip(),
                "login": int(payload.login),
            }

    async def test_saved_profile(self, db: Session, profile_id: int, scope: TenantScope) -> dict[str, Any]:
        profile = self.get_profile(db, profile_id, scope)
        validation = await self._validate_profile_connection(profile)
        try:
            self._persist_validation_result(db, profile, validation)
        except PermissionError as exc:
            return {"ok": False, "error": str(exc), "profile": self._serialize_profile(profile)}
        response: dict[str, Any] = {
            "ok": validation["ok"],
            "profile": self._serialize_profile(profile),
        }
        if validation["ok"]:
            response["account"] = validation["account"]
            response["active_positions"] = validation["active_positions"]
            response["algo_trading_enabled"] = validation.get("algo_trading_enabled")
        else:
            response["error"] = validation["error"]
        return response

    def build_preview_settings_from_payload(self, payload: Mt5ProfileCreateRequest) -> Settings:
        return self.settings.model_copy(update=self._build_payload_runtime_update(payload))

    def build_preview_settings_from_profile(self, db: Session, profile_id: int, scope: TenantScope) -> tuple[Settings, dict[str, Any]]:
        profile = self.get_profile(db, profile_id, scope)
        serialized = self._serialize_profile(profile)
        update = self._build_runtime_update(profile)
        update.update(profile_live_runtime_update(db, profile.tenant_id, profile.id))
        base = self.settings.model_copy(update=update)
        effective = RiskOverrideService(self.settings).get_effective_risk_settings(db, scope, profile.id, base)
        return effective, serialized

    def capture_runtime_state(self, runtime_settings: Settings | None = None) -> dict[str, Any]:
        target_settings = runtime_settings or self.settings
        return {
            "mt5_terminal_path": target_settings.mt5_terminal_path,
            "mt5_login": target_settings.mt5_login,
            "mt5_password": target_settings.mt5_password,
            "mt5_server": target_settings.mt5_server,
            "mt5_symbol": target_settings.mt5_symbol,
            "mt5_symbols": target_settings.mt5_symbols,
            "market_data_symbol": target_settings.market_data_symbol,
            "mt5_volume_lots": target_settings.mt5_volume_lots,
        }

    def restore_runtime_state(
        self,
        runtime_settings: Settings | None,
        runtime_state: dict[str, Any],
        trading_service: Any | None = None,
    ) -> None:
        target_settings = runtime_settings or self.settings
        self._apply_runtime_update(target_settings, runtime_state, trading_service=trading_service)

    def build_worker_settings(self, db: Session, profile_id: int, scope: TenantScope) -> Settings:
        profile = self.get_profile(db, profile_id, scope)
        update = self._build_runtime_update(profile)
        # Phase 3: the worker loads the active user live config bound to this
        # profile when one exists. Otherwise it loads the active Beacon default.
        # An inactive bound user live config stays in force so orders fail closed.
        update.update(profile_live_runtime_update(db, profile.tenant_id, profile.id))
        base = self.settings.model_copy(update=update)
        return RiskOverrideService(self.settings).get_effective_risk_settings(db, scope, profile.id, base)

    def _resolve_profile_strategy_config_id(
        self, db: Session, scope: TenantScope, strategy_config_id: int | None
    ) -> int | None:
        """Return the config id a live MT5 profile may carry, or None.

        Step 8/10 guard: an MT5 profile is the live order path, so it may
        only point at the tenant's active Beacon default config. A user
        paper config (or an unknown id) is refused here, so a paper config
        can never be selected for live orders through a profile.
        """
        if strategy_config_id is None:
            return None
        config_id = int(strategy_config_id)
        config_service = StrategyConfigService(self.settings)
        # Creates the locked Beacon default when it is missing, so the
        # comparison below always has the live row to check against.
        config_service.ensure_beacon_default(db, scope)
        # get_config raises StrategyConfigError (a ValueError) when the id
        # is unknown or belongs to another tenant.
        config = config_service.get_config(db, scope, config_id)
        if config.track != "beacon_default" or config.status != "active":
            raise ValueError(
                "A user paper strategy config cannot be used for live MT5 profiles. "
                "Paper configs run in the paper ledger only."
            )
        return config_id

    def _deactivate_tenant_profiles(self, db: Session, tenant_id: str) -> None:
        statement = select(Mt5Profile).where(Mt5Profile.tenant_id == tenant_id, Mt5Profile.is_active.is_(True))
        for profile in db.scalars(statement).all():
            profile.is_active = False
            profile.updated_at = datetime.now(UTC)
            db.add(profile)
        db.flush()

    def _get_fernet(self) -> Fernet:
        raw_key = self.settings.mt5_profile_encryption_key.strip()
        if not raw_key:
            raise ValueError("MT5 profile encryption key is not configured. Set MT5_PROFILE_ENCRYPTION_KEY to a Fernet key.")
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception as exc:
            raise ValueError("MT5 profile encryption key is invalid. Use Fernet.generate_key() output.") from exc

    async def _fetch_algo_trading_status(self, client: Any) -> bool | None:
        """Read terminal_info().trade_allowed. None means Unknown."""
        getter = getattr(client, "get_terminal_info", None)
        if getter is None:
            return None
        try:
            info = await getter()
        except Exception:
            return None
        if not isinstance(info, dict):
            return None
        value = info.get("trade_allowed")
        if value is None:
            return None
        return bool(value)

    async def refresh_algo_trading_status(
        self, db: Session, profile_id: int, scope: TenantScope
    ) -> dict[str, Any]:
        """Read AutoTrading from the terminal and store it on the profile."""
        profile = self.get_profile(db, profile_id, scope)
        temp_settings = self.settings.model_copy(update=self._build_runtime_update(profile))
        client = self.mt5_client_factory(temp_settings)
        profile.algo_trading_enabled = await self._fetch_algo_trading_status(client)
        profile.updated_at = datetime.now(UTC)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        return self._serialize_profile(profile)

    async def _fetch_broker_symbols(self, client: Any) -> list[str] | None:
        """Read broker symbols after a successful login; return None on any failure."""
        getter = getattr(client, "get_symbols", None)
        if getter is None:
            return None
        try:
            fetched = await getter()
        except Exception:
            return None
        if not isinstance(fetched, list):
            return None
        cleaned = [str(item).strip() for item in fetched if str(item).strip()]
        return cleaned or None

    def _normalize_symbols(self, symbols: list[str]) -> list[str]:
        return [item.strip() for item in symbols if item.strip()]

    def _resolve_primary_symbol(self, primary_symbol: str | None, symbols: list[str]) -> tuple[str | None, list[str]]:
        resolved_symbols: list[str] = []
        candidate = (primary_symbol or "").strip() or None
        if candidate:
            resolved_symbols.append(candidate)
        for item in self._normalize_symbols(symbols):
            if item not in resolved_symbols:
                resolved_symbols.append(item)
        resolved_primary = resolved_symbols[0] if resolved_symbols else None
        return resolved_primary, resolved_symbols

    def _decrypt_password(self, encrypted_value: str) -> str:
        fernet = self._get_fernet()
        return fernet.decrypt(encrypted_value.encode("utf-8")).decode("utf-8")

    async def _validate_profile_connection(self, profile: Mt5Profile) -> dict[str, Any]:
        temp_settings = self.settings.model_copy(update=self._build_runtime_update(profile))
        client = self.mt5_client_factory(temp_settings)
        try:
            account = await client.get_account_info()
            active_positions = None
            if hasattr(client, "get_active_positions_count"):
                active_positions = await client.get_active_positions_count()
            symbols = await self._fetch_broker_symbols(client)
            return {
                "ok": True,
                "account": {
                    "equity": float(account.get("equity") or 0.0),
                    "balance": float(account.get("balance") or 0.0),
                    "trade_mode": account.get("trade_mode"),
                    "trade_mode_label": trade_mode_label(
                        int(account["trade_mode"]) if account.get("trade_mode") is not None else None
                    ),
                    "login": account.get("login"),
                    "server": account.get("server"),
                },
                "verified": {
                    "trade_mode": account.get("trade_mode"),
                    "login": account.get("login"),
                    "server": account.get("server"),
                },
                "active_positions": active_positions,
                "symbols": symbols,
                "algo_trading_enabled": await self._fetch_algo_trading_status(client),
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "account": None,
                "active_positions": None,
                "algo_trading_enabled": None,
                "error": self._safe_connection_error(exc),
            }

    @staticmethod
    def _safe_connection_error(exc: Exception) -> str:
        message = str(exc).lower()
        if "authorization" in message or "login" in message or "credential" in message:
            return "MT5 authorization failed. Verify the account credentials and broker server."
        if "timeout" in message or "ipc" in message:
            return "MT5 terminal connection timed out."
        if "initialize" in message or "terminal" in message:
            return "MT5 terminal initialization failed."
        return "MT5 connection test failed."

    def _persist_validation_result(self, db: Session, profile: Mt5Profile, validation: dict[str, Any]) -> None:
        if validation.get("ok"):
            proven = validation.get("verified") or (validation.get("account") or {})
            # The demo-account gate runs here, so every path that saves a
            # validation result (test, activate, apply-if-valid) is gated.
            require_verified_demo_account(db, profile.tenant_id, profile, proven)
            mode = proven.get("trade_mode")
            try:
                profile.verified_trade_mode = int(mode) if mode is not None else None
            except (TypeError, ValueError):
                profile.verified_trade_mode = None
            login = proven.get("login")
            try:
                profile.verified_login = int(login) if login is not None else None
            except (TypeError, ValueError):
                profile.verified_login = None
            server = proven.get("server")
            profile.verified_server = str(server).strip()[:100] if server else None
            # Store the broker's symbol list after a successful login. Keep the
            # existing primary symbol first when the broker still lists it.
            fetched_symbols = validation.get("symbols")
            if isinstance(fetched_symbols, list):
                cleaned = [str(item).strip() for item in fetched_symbols if str(item).strip()]
                if cleaned:
                    existing_primary = (profile.symbols_csv or "").split(",", 1)[0].strip()
                    if existing_primary and existing_primary in cleaned:
                        cleaned = [existing_primary, *[item for item in cleaned if item != existing_primary]]
                    profile.symbols_csv = ",".join(cleaned)
        validated_at = datetime.now(UTC)
        if validation.get("ok"):
            status = validation.get("algo_trading_enabled")
            profile.algo_trading_enabled = None if status is None else bool(status)
        else:
            profile.algo_trading_enabled = None
        profile.last_connection_ok = bool(validation["ok"])
        profile.last_connection_error = None if validation["ok"] else str(validation["error"] or "Connection test failed")[:255]
        profile.last_validated_at = validated_at
        profile.updated_at = validated_at
        db.add(profile)
        db.commit()
        db.refresh(profile)

    def _apply_runtime_update(
        self,
        target_settings: Settings,
        runtime_update: dict[str, Any],
        trading_service: Any | None = None,
    ) -> None:
        for key, value in runtime_update.items():
            setattr(target_settings, key, value)

        if trading_service is None:
            return

        trading_service.settings = target_settings
        trading_service.mt5 = self.mt5_client_factory(target_settings)
        mode = str(getattr(target_settings, "strategy_execution_mode", "all")).lower()
        import json as _json

        parameters_json = getattr(target_settings, "strategy_parameters_json", "{}")
        try:
            parameters = _json.loads(parameters_json or "{}")
        except ValueError:
            parameters = {}
        if not isinstance(parameters, dict):
            parameters = {}
        # Recreate the engine so single/all mode switches match worker hot reload.
        # Strategy names come from enabled_strategies; parameters come from the
        # active config row.
        if mode == "single":
            new_engine = SingleStrategyEngine(target_settings, strategy_parameters=parameters)
        else:
            new_engine = StrategyEngine(target_settings, strategy_parameters=parameters)
        trading_service.strategy_engine = new_engine
        engine = new_engine
        engine.settings = target_settings
        # Governance: in single mode only the chosen strategy votes.
        if mode == "single":
            chosen = str(getattr(target_settings, "single_strategy_name", "") or "").strip()
            names = list(getattr(engine, "active_strategy_names", []) or [])
            if not chosen and names:
                chosen = names[0]
            if chosen:
                try:
                    engine.apply_governance([chosen])
                except ValueError:
                    pass
            dependent = getattr(trading_service, "_execution", None)
            if dependent is not None and hasattr(dependent, "strategy_engine"):
                dependent.strategy_engine = engine
            dependent = getattr(trading_service, "_backtesting", None)
            if dependent is not None and hasattr(dependent, "strategy_engine"):
                dependent.strategy_engine = engine
        position_management = getattr(trading_service, "position_management", None)
        if position_management is not None:
            position_management.settings = target_settings
        if hasattr(trading_service, "mt5_execution"):
            trading_service.mt5_execution.settings = target_settings
            trading_service.mt5_execution.mt5 = trading_service.mt5
            mt5_position_management = getattr(trading_service.mt5_execution, "position_management", None)
            if mt5_position_management is not None:
                mt5_position_management.settings = target_settings

    def _build_payload_runtime_update(self, payload: Mt5ProfileCreateRequest, tenant_id: Any = None) -> dict[str, Any]:
        primary_symbol, normalized_symbols = self._resolve_primary_symbol(payload.primary_symbol, payload.symbols)
        market_data_symbol = self.settings.market_data_symbol
        if self.settings.effective_market_data_provider == "mt5":
            market_data_symbol = primary_symbol or self.settings.mt5_symbol
        return {
            "mt5_terminal_path": self._resolve_terminal_path(payload.terminal_path, tenant_id=tenant_id),
            "mt5_login": int(payload.login),
            "mt5_password": payload.password,
            "mt5_server": payload.server.strip(),
            "mt5_symbol": primary_symbol or self.settings.mt5_symbol,
            "mt5_symbols": ",".join(normalized_symbols),
            "market_data_symbol": market_data_symbol,
            "mt5_volume_lots": float(payload.volume_lots),
        }

    def _resolve_terminal_path(
        self,
        profile_path: Any = None,
        *,
        tenant_id: Any = None,
        profile_id: Any = None,
        multi_tenant: bool | None = None,
        terminal_root: str | None = None,
    ) -> str:
        """Resolve the terminal path for one profile.

        In hosted (multi-tenant) mode the profile's own folder wins and the
        shared machine path is never used as a fallback. In legacy single-user
        mode the machine path keeps winning as before.
        """
        machine_path = (self.settings.mt5_terminal_path or "").strip()
        stored_path = ""
        if isinstance(profile_path, str):
            stored_path = profile_path.strip()
        elif profile_path is not None:
            stored_path = str(profile_path).strip()

        if multi_tenant is None:
            multi_tenant = bool(getattr(self.settings, "saas_multi_tenant", False))
        if terminal_root is None:
            terminal_root = (getattr(self.settings, "mt5_terminal_root", "") or "").strip()
        else:
            terminal_root = str(terminal_root).strip()

        def under_root(candidate: str) -> bool:
            if not terminal_root:
                return True
            try:
                return Path(candidate).resolve().is_relative_to(Path(terminal_root).resolve())
            except (ValueError, OSError):
                return str(Path(candidate)).startswith(str(Path(terminal_root)))

        # Hosted / multi-tenant mode: fail closed, never fall back to the
        # shared machine terminal.
        if multi_tenant:
            if stored_path and Path(stored_path).exists():
                if terminal_root and not under_root(stored_path):
                    raise ValueError(
                        f"MT5 terminal path {stored_path!r} is outside MT5_TERMINAL_ROOT {terminal_root!r}."
                    )
                return stored_path
            if terminal_root and tenant_id is not None and profile_id is not None:
                candidate = str(
                    Path(terminal_root) / str(tenant_id) / f"profile-{profile_id}" / "terminal64.exe"
                )
                if Path(candidate).exists():
                    if not under_root(candidate):
                        raise ValueError(
                            f"MT5 terminal path {candidate!r} is outside MT5_TERMINAL_ROOT {terminal_root!r}."
                        )
                    return candidate
            # Missing profile path: fail closed.
            raise RuntimeError(
                "MT5 terminal path is not set for this profile. "
                "Set a per-profile terminal path under MT5_TERMINAL_ROOT."
            )

        # Legacy single-user mode: keep the old behaviour.
        if stored_path and Path(stored_path).exists():
            if machine_path and stored_path != machine_path:
                logger.info("Using the profile MT5 path %s; the machine path %s is ignored.", stored_path, machine_path)
            return stored_path
        if machine_path and Path(machine_path).exists():
            if stored_path:
                logger.warning("The profile MT5 path %s does not exist; using the machine path %s.", stored_path, machine_path)
            return machine_path
        return machine_path or stored_path

    def _build_runtime_update(self, profile: Mt5Profile) -> dict[str, Any]:
        primary_symbol, normalized_symbols = self._resolve_primary_symbol(None, profile.symbols_csv.split(",") if profile.symbols_csv else [])
        market_data_symbol = self.settings.market_data_symbol
        if self.settings.effective_market_data_provider == "mt5":
            market_data_symbol = primary_symbol or self.settings.mt5_symbol
        return {
            "mt5_terminal_path": self._resolve_terminal_path(profile.terminal_path, tenant_id=profile.tenant_id, profile_id=profile.id),
            "mt5_login": int(profile.login),
            "mt5_password": self._decrypt_password(profile.password_encrypted),
            "mt5_server": profile.server,
            "mt5_symbol": primary_symbol or self.settings.mt5_symbol,
            "mt5_symbols": ",".join(normalized_symbols),
            "market_data_symbol": market_data_symbol,
            "mt5_volume_lots": float(profile.volume_lots),
            "signal_engine_key": profile.signal_engine_key,
            "strategy_execution_mode": profile.strategy_execution_mode,
            "single_strategy_name": profile.single_strategy_name,
        }

    def _serialize_profile(self, profile: Mt5Profile) -> dict[str, Any]:
        primary_symbol, normalized_symbols = self._resolve_primary_symbol(None, profile.symbols_csv.split(",") if profile.symbols_csv else [])
        return {
            "id": profile.id,
            "label": profile.label,
            "login": profile.login,
            "server": profile.server,
            "terminal_configured": bool(profile.terminal_path),
            "terminal_path": profile.terminal_path,
            "worker_host_id": profile.worker_host_id,
            "algo_trading_enabled": profile.algo_trading_enabled,
            "primary_symbol": primary_symbol,
            "symbols": normalized_symbols,
            "volume_lots": float(profile.volume_lots),
            "signal_engine_key": profile.signal_engine_key,
            "strategy_execution_mode": profile.strategy_execution_mode,
            "single_strategy_name": profile.single_strategy_name,
            "previous_signal_engine_key": profile.previous_signal_engine_key,
            "previous_strategy_execution_mode": profile.previous_strategy_execution_mode,
            "is_active": bool(profile.is_active),
            "strategy_config_id": profile.strategy_config_id,
            "password_configured": bool(profile.password_encrypted),
            "password_mask": "********" if profile.password_encrypted else "",
            "last_connection_ok": profile.last_connection_ok,
            "last_connection_error": profile.last_connection_error,
            "last_validated_at": profile.last_validated_at.isoformat() if profile.last_validated_at else None,
            "verified_trade_mode": profile.verified_trade_mode,
            "verified_trade_mode_label": trade_mode_label(profile.verified_trade_mode),
            "verified_login": profile.verified_login,
            "verified_server": profile.verified_server,
            "created_at": profile.created_at.isoformat() if profile.created_at else None,
            "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
        }
