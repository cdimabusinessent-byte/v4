"""Per-profile risk and control overrides for advanced traders."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Mt5Profile, Mt5ProfileRiskOverride, TenantRiskDefault
from app.services.entitlements import require_advanced_customization
from app.services.tenancy import TenantScope, record_tenant_audit


def auto_trading_allowed(settings: Any, as_of: Any = None) -> bool:
    return RiskOverrideService.auto_trading_allowed(settings, as_of)


def session_filter_allows(settings: Any, as_of: Any = None) -> bool:
    return RiskOverrideService.session_filter_allows(settings, as_of)

RISK_FIELDS = [
    "risk_daily_loss_limit_pct",
    "risk_daily_loss_kill_switch_pct",
    "risk_weekly_loss_limit_pct",
    "risk_total_drawdown_limit_pct",
    "risk_max_consecutive_losses",
    "risk_correlation_cap",
    "risk_portfolio_var_limit_pct",
    "risk_portfolio_es_limit_pct",
    "risk_max_marginal_var_increase_pct",
    "risk_mt5_per_trade_pct",
    "risk_max_per_trade_pct",
    "risk_mt5_max_active_positions",
    "risk_min_seconds_between_trades",
    "risk_max_quote_exposure_pct",
    "risk_max_loss_per_trade_pct",
    "risk_max_position_size_quote",
    "risk_max_portfolio_exposure_quote",
    "risk_max_concurrent_positions",
    "risk_max_spread_pct",
    "risk_max_slippage_pct",
    "risk_max_spread_pips",
]

EXIT_PLAN_KEYS = {
    "use_auto_exit_plan",
    "break_even_r",
    "partial_target_r",
    "partial_fraction",
    "trailing_distance_r",
    "maximum_holding_minutes",
    "trailing_mode",
    "trend_break_exit_enabled",
}

PERCENT_FIELDS = {
    "risk_daily_loss_limit_pct",
    "risk_daily_loss_kill_switch_pct",
    "risk_weekly_loss_limit_pct",
    "risk_total_drawdown_limit_pct",
    "risk_max_marginal_var_increase_pct",
    "risk_mt5_per_trade_pct",
    "risk_max_per_trade_pct",
    "risk_max_quote_exposure_pct",
    "risk_max_loss_per_trade_pct",
    "risk_max_spread_pct",
    "risk_max_slippage_pct",
    "risk_portfolio_var_limit_pct",
    "risk_portfolio_es_limit_pct",
}


class RiskOverrideService:
    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    def _profile(self, db: Session, scope: TenantScope, profile_id: int) -> Mt5Profile:
        profile = db.get(Mt5Profile, profile_id)
        if profile is None or profile.tenant_id != scope.tenant_id:
            raise ValueError("Profile not found for this tenant.")
        return profile

    def _tenant_row(self, db: Session, scope: TenantScope) -> TenantRiskDefault | None:
        return db.scalar(
            select(TenantRiskDefault).where(TenantRiskDefault.tenant_id == scope.tenant_id)
        )

    def get_tenant_risk_defaults(self, db: Session, scope: TenantScope) -> dict[str, Any] | None:
        row = self._tenant_row(db, scope)
        if row is None or not row.is_active:
            return None
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "auto_trading_enabled", "session_filter_json", "updated_by", "is_active"]}

    def update_tenant_risk_defaults(self, db: Session, scope: TenantScope, payload: dict[str, Any]) -> dict[str, Any]:
        require_advanced_customization(db, scope)
        cleaned = self._validate(payload)
        row = self._tenant_row(db, scope)
        if row is None:
            row = TenantRiskDefault(tenant_id=scope.tenant_id, is_active=True)
            db.add(row)
        row.is_active = True
        for key, value in cleaned.items():
            setattr(row, key, value)
        if "updated_by" in payload:
            row.updated_by = str(payload["updated_by"])[:64]
        db.flush()
        record_tenant_audit(
            db,
            scope,
            action="TENANT_RISK_DEFAULTS_UPDATED",
            resource_type="tenant_risk_default",
            resource_id=scope.tenant_id,
            details={"changed_fields": sorted(cleaned.keys())},
            commit=False,
        )
        db.commit()
        db.refresh(row)
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "auto_trading_enabled", "session_filter_json", "is_active", "updated_by"]}

    def reset_tenant_risk_defaults(self, db: Session, scope: TenantScope) -> None:
        require_advanced_customization(db, scope)
        row = self._tenant_row(db, scope)
        if row is not None:
            db.delete(row)
            db.flush()
        record_tenant_audit(
            db,
            scope,
            action="TENANT_RISK_DEFAULTS_RESET",
            resource_type="tenant_risk_default",
            resource_id=scope.tenant_id,
            details={},
            commit=False,
        )
        db.commit()

    def get_profile_override(self, db: Session, scope: TenantScope, profile_id: int) -> dict[str, Any] | None:
        self._profile(db, scope, profile_id)
        row = db.scalar(
            select(Mt5ProfileRiskOverride).where(
                Mt5ProfileRiskOverride.tenant_id == scope.tenant_id,
                Mt5ProfileRiskOverride.profile_id == profile_id,
            )
        )
        if row is None or not row.is_active:
            return None
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "auto_trading_enabled", "session_filter_json", "updated_by", "is_active"]}

    def _validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for field in RISK_FIELDS:
            if field not in payload:
                continue
            value = payload[field]
            if value is None:
                cleaned[field] = None
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{field} must be a number.")
            integer_fields = {"risk_max_consecutive_losses", "risk_mt5_max_active_positions", "risk_min_seconds_between_trades", "risk_max_concurrent_positions"}
            if field in integer_fields:
                if not float(value).is_integer():
                    raise ValueError(f"{field} must be a whole number.")
                value = int(value)
            else:
                value = float(value)
            if value < 0:
                raise ValueError(f"{field} must be non-negative.")
            if field in PERCENT_FIELDS and value > 100:
                raise ValueError(f"{field} must be between 0 and 100.")
            cap = getattr(self.settings, field, None)
            if cap is not None and cap > 0 and value > float(cap):
                raise ValueError(f"{field} cannot exceed the platform limit of {cap}.")
            cleaned[field] = value
        if "exit_plan_json" in payload:
            if payload["exit_plan_json"] is None:
                cleaned["exit_plan_json"] = None
            else:
                cleaned["exit_plan_json"] = self._validate_exit_plan(payload["exit_plan_json"])
        if "symbol_volume_json" in payload:
            if payload["symbol_volume_json"] is None:
                cleaned["symbol_volume_json"] = None
            else:
                raw = payload["symbol_volume_json"]
                if isinstance(raw, str):
                    try:
                        parsed = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ValueError("symbol_volume_json must be valid JSON.") from exc
                else:
                    parsed = raw
                if not isinstance(parsed, dict):
                    raise ValueError("symbol_volume_json must be a JSON object.")
                for key, value in parsed.items():
                    if not isinstance(key, str) or not key.strip():
                        raise ValueError("symbol_volume_json keys must be symbol names.")
                    if value is None:
                        continue
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise ValueError("symbol_volume_json values must be numbers or null.")
                    if float(value) < 0:
                        raise ValueError("symbol_volume_json values must be non-negative.")
                json.dumps(parsed)
                cleaned["symbol_volume_json"] = payload["symbol_volume_json"] if isinstance(payload["symbol_volume_json"], str) else json.dumps(parsed)
        if "auto_trading_enabled" in payload:
            value = payload["auto_trading_enabled"]
            if value is None:
                cleaned["auto_trading_enabled"] = None
            elif isinstance(value, bool):
                cleaned["auto_trading_enabled"] = value
            else:
                raise ValueError("auto_trading_enabled must be true or false.")
        if "session_filter_json" in payload:
            if payload["session_filter_json"] is None:
                cleaned["session_filter_json"] = None
            else:
                raw = payload["session_filter_json"]
                if isinstance(raw, str):
                    try:
                        parsed = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ValueError("session_filter_json must be valid JSON.") from exc
                else:
                    parsed = raw
                if not isinstance(parsed, dict):
                    raise ValueError("session_filter_json must be a JSON object.")
                json.dumps(parsed)
                cleaned["session_filter_json"] = payload["session_filter_json"] if isinstance(payload["session_filter_json"], str) else json.dumps(parsed)
        return cleaned

    @staticmethod
    def apply_symbol_controls(settings: Any, symbol_volume_json: Any) -> None:
        """Narrow the profile symbol list using a per-symbol volume map.

        A value of ``0`` (or ``false``) disables the symbol. ``null`` keeps it
        enabled with the default volume. A positive number keeps the symbol
        enabled and records that volume for the symbol. Unknown symbols are
        left untouched.
        """
        if not symbol_volume_json:
            # No overrides: inherit whatever volumes are already applied.
            return
        try:
            parsed = json.loads(symbol_volume_json) if isinstance(symbol_volume_json, str) else symbol_volume_json
        except (json.JSONDecodeError, TypeError):
            return
        if not isinstance(parsed, dict):
            return
        current = [item.strip() for item in str(getattr(settings, "mt5_symbols", "")).split(",") if item.strip()]
        if not current:
            primary = str(getattr(settings, "mt5_symbol", "") or "").strip()
            if primary:
                current = [primary]
        if not current:
            return
        enabled: list[str] = []
        volumes: dict[str, float] = {}
        for symbol in current:
            if symbol in parsed:
                value = parsed[symbol]
                if value is False or value == 0 or value is None:
                    # Disabled when 0/false; null keeps enabled with default.
                    if value is False or value == 0:
                        continue
                if value is not None and value is not False and value != 0:
                    try:
                        numeric = float(value)
                    except (TypeError, ValueError):
                        numeric = None
                    if numeric is not None and numeric > 0:
                        volumes[symbol] = numeric
            enabled.append(symbol)
        # Apply the filtered symbol list, including the empty case so disabled
        # symbols cannot keep running through a fallback.
        settings.mt5_symbols = ",".join(enabled)
        if enabled:
            settings.mt5_symbol = enabled[0]
        else:
            settings.mt5_symbol = ""
        # Record per-symbol volumes for downstream volume application.
        try:
            settings.mt5_symbol_volumes_json = json.dumps(volumes, sort_keys=True)
        except Exception:
            pass
        # Backward-compatible single global volume for the primary symbol.
        primary = str(getattr(settings, "mt5_symbol", "") or "").strip()
        if primary and primary in volumes:
            try:
                settings.mt5_volume_lots = float(volumes[primary])
            except (TypeError, ValueError):
                pass
        elif len(volumes) == 1:
            try:
                settings.mt5_volume_lots = float(next(iter(volumes.values())))
            except (TypeError, ValueError):
                pass

    def _validate_exit_plan(self, raw: Any) -> str:
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError("exit_plan_json must be valid JSON.") from exc
        else:
            parsed = raw
        if not isinstance(parsed, dict):
            raise ValueError("exit_plan_json must be a JSON object.")
        unknown = set(parsed) - EXIT_PLAN_KEYS
        if unknown:
            raise ValueError(f"Unknown exit plan field(s): {', '.join(sorted(unknown))}.")
        # Build a merged view over platform defaults for validation.
        merged = {
            "use_auto_exit_plan": bool(getattr(self.settings, "use_auto_exit_plan", True)),
            "break_even_r": float(getattr(self.settings, "break_even_r", 1.0)),
            "partial_target_r": float(getattr(self.settings, "partial_target_r", 2.0)),
            "partial_fraction": float(getattr(self.settings, "partial_fraction", 0.5)),
            "trailing_distance_r": float(getattr(self.settings, "trailing_distance_r", 1.0)),
            "maximum_holding_minutes": int(float(getattr(self.settings, "maximum_holding_minutes", 1440))),
            "trailing_mode": str(getattr(self.settings, "trailing_mode", "r") or "r").lower(),
            "trend_break_exit_enabled": bool(getattr(self.settings, "trend_break_exit_enabled", False)),
        }
        for key, value in parsed.items():
            if key == "use_auto_exit_plan" or key == "trend_break_exit_enabled":
                if not isinstance(value, bool):
                    raise ValueError(f"{key} must be true or false.")
                merged[key] = value
            elif key == "trailing_mode":
                mode = str(value or "").strip().lower()
                if mode not in {"r", "atr"}:
                    raise ValueError("trailing_mode must be r or atr.")
                merged[key] = mode
            elif key == "maximum_holding_minutes":
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{key} must be a number.")
                if not float(value).is_integer():
                    raise ValueError(f"{key} must be a whole number.")
                merged[key] = int(value)
            else:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{key} must be a number.")
                merged[key] = float(value)
        from app.services.position_management import PositionManagementService

        try:
            PositionManagementService(SimpleNamespace(**{k: merged[k] for k in ("use_auto_exit_plan", "break_even_r", "partial_target_r", "partial_fraction", "trailing_distance_r", "maximum_holding_minutes")})).exit_policy()
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return json.dumps(parsed, sort_keys=True)

    @staticmethod
    def apply_exit_plan(settings: Any, exit_plan_json: Any) -> None:
        if not exit_plan_json:
            return
        try:
            parsed = json.loads(exit_plan_json) if isinstance(exit_plan_json, str) else exit_plan_json
        except (json.JSONDecodeError, TypeError):
            return
        if not isinstance(parsed, dict):
            return
        for key, value in parsed.items():
            if key not in EXIT_PLAN_KEYS:
                continue
            if key == "maximum_holding_minutes":
                try:
                    setattr(settings, key, int(float(value)))
                except (TypeError, ValueError):
                    continue
            elif key in {"use_auto_exit_plan", "trend_break_exit_enabled"}:
                setattr(settings, key, bool(value))
            elif key == "trailing_mode":
                setattr(settings, key, str(value or "r").strip().lower())
            else:
                try:
                    setattr(settings, key, float(value))
                except (TypeError, ValueError):
                    continue

    @staticmethod
    def apply_auto_trading(settings: Any, auto_trading_enabled: Any, session_filter_json: Any) -> None:
        if auto_trading_enabled is not None:
            try:
                setattr(settings, "auto_trading_enabled", bool(auto_trading_enabled))
            except (TypeError, ValueError):
                pass
        if session_filter_json:
            try:
                parsed = json.loads(session_filter_json) if isinstance(session_filter_json, str) else session_filter_json
                if isinstance(parsed, dict):
                    setattr(settings, "session_filter_json", json.dumps(parsed, sort_keys=True))
            except (json.JSONDecodeError, TypeError):
                pass
        else:
            # Keep an explicit empty default so callers can tell that no
            # session restriction was configured.
            if not hasattr(settings, "session_filter_json"):
                setattr(settings, "session_filter_json", "{}")

    @staticmethod
    def _as_datetime(as_of: Any = None) -> datetime:
        if as_of is None:
            return datetime.now(UTC)
        if isinstance(as_of, datetime):
            return as_of.astimezone(UTC) if as_of.tzinfo else as_of.replace(tzinfo=UTC)
        return datetime.now(UTC)

    @staticmethod
    def session_filter_allows(settings: Any, as_of: Any = None) -> bool:
        """Return True when the current time is inside the configured filter.

        Supported shapes (all optional, combinable):
        - ``{"allowed_hours": [7, 8, 9]}`` UTC hours that may trade.
        - ``{"start_hour": 7, "end_hour": 17}`` half-open UTC range,
          with wrap-around when start > end.
        - ``{"allowed_sessions": ["London session", ...]}`` named sessions
          from ``SessionAnalyzer.SESSION_WINDOWS_UTC``.
        - ``{"allowed_weekdays": [0, 1, 2, 3, 4]}`` Monday=0.
        - ``{"enabled": false}`` disables trading at all times.
        An empty object (or missing value) allows every time.
        """
        raw = getattr(settings, "session_filter_json", None)
        if not raw:
            return True
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except (json.JSONDecodeError, TypeError):
            return True
        if not isinstance(parsed, dict) or not parsed:
            return True
        now = RiskOverrideService._as_datetime(as_of)
        hour = now.hour
        weekday = now.weekday()

        # An explicit disable flag blocks everything.
        if parsed.get("enabled") is False or parsed.get("allow") is False or parsed.get("auto_trading_enabled") is False:
            return False

        # Hour lists.
        for key in ("allowed_hours", "hours", "allowed_hour", "allowed_utc_hours"):
            value = parsed.get(key)
            if isinstance(value, (list, tuple)):
                try:
                    if hour not in {int(item) for item in value}:
                        return False
                except (TypeError, ValueError):
                    pass
                return True

        # Hour range, with wrap-around support.
        for start_key, end_key in (("start_hour", "end_hour"), ("start", "end"), ("from_hour", "to_hour"), ("from", "to")):
            if start_key in parsed or end_key in parsed:
                try:
                    start = int(parsed.get(start_key, 0))
                    end = int(parsed.get(end_key, 24))
                except (TypeError, ValueError):
                    return True
                if start <= end:
                    if not (start <= hour < end):
                        return False
                else:
                    if not (hour >= start or hour < end):
                        return False
                return True

        # Weekday filter.
        for key in ("allowed_weekdays", "weekdays"):
            value = parsed.get(key)
            if isinstance(value, (list, tuple)):
                try:
                    if weekday not in {int(item) for item in value}:
                        return False
                except (TypeError, ValueError):
                    pass
                return True

        # Named session filter. Empty list means no restriction.
        for key in ("allowed_sessions", "sessions", "session_names", "allowed_session_names"):
            value = parsed.get(key)
            if isinstance(value, (list, tuple)):
                if not value:
                    return True
                try:
                    from app.domain.analysis.session_analyzer import SessionAnalyzer

                    active = SessionAnalyzer(settings).get_active_sessions(now)
                except Exception:
                    active = []
                allowed = {str(item).strip().lower() for item in value}
                if not any(str(session).strip().lower() in allowed for session in active):
                    return False
                return True

        # Unknown shape: do not block.
        return True

    @staticmethod
    def auto_trading_allowed(settings: Any, as_of: Any = None) -> bool:
        if getattr(settings, "auto_trading_enabled", None) is False:
            return False
        return RiskOverrideService.session_filter_allows(settings, as_of)

    # Backwards-friendly aliases.
    @staticmethod
    def is_auto_trading_allowed(settings: Any, as_of: Any = None) -> bool:
        return RiskOverrideService.auto_trading_allowed(settings, as_of)

    @staticmethod
    def is_session_allowed(settings: Any, as_of: Any = None) -> bool:
        return RiskOverrideService.session_filter_allows(settings, as_of)
    def update_profile_overrides(self, db: Session, scope: TenantScope, profile_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        require_advanced_customization(db, scope)
        self._profile(db, scope, profile_id)
        cleaned = self._validate(payload)
        row = db.scalar(
            select(Mt5ProfileRiskOverride).where(
                Mt5ProfileRiskOverride.tenant_id == scope.tenant_id,
                Mt5ProfileRiskOverride.profile_id == profile_id,
            )
        )
        changed = sorted(cleaned.keys())
        if row is None:
            row = Mt5ProfileRiskOverride(tenant_id=scope.tenant_id, profile_id=profile_id, is_active=True)
            db.add(row)
        row.is_active = True
        for key, value in cleaned.items():
            setattr(row, key, value)
        if "updated_by" in payload:
            row.updated_by = str(payload["updated_by"])[:64]
        db.flush()
        record_tenant_audit(
            db,
            scope,
            action="RISK_OVERRIDES_UPDATED",
            resource_type="mt5_profile_risk_override",
            resource_id=profile_id,
            details={"profile_id": profile_id, "changed_fields": changed},
            commit=False,
        )
        db.commit()
        db.refresh(row)
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "auto_trading_enabled", "session_filter_json", "is_active", "updated_by"]}

    def reset_profile_overrides(self, db: Session, scope: TenantScope, profile_id: int) -> None:
        require_advanced_customization(db, scope)
        self._profile(db, scope, profile_id)
        row = db.scalar(
            select(Mt5ProfileRiskOverride).where(
                Mt5ProfileRiskOverride.tenant_id == scope.tenant_id,
                Mt5ProfileRiskOverride.profile_id == profile_id,
            )
        )
        if row is not None:
            db.delete(row)
            db.flush()
        record_tenant_audit(
            db,
            scope,
            action="RISK_OVERRIDES_RESET",
            resource_type="mt5_profile_risk_override",
            resource_id=profile_id,
            details={"profile_id": profile_id},
            commit=False,
        )
        db.commit()

    def downgrade_tenant(self, db: Session, scope: TenantScope) -> None:
        db.execute(
            update(Mt5ProfileRiskOverride)
            .where(Mt5ProfileRiskOverride.tenant_id == scope.tenant_id)
            .values(is_active=False, updated_at=datetime.now(UTC))
        )
        db.execute(
            update(TenantRiskDefault)
            .where(TenantRiskDefault.tenant_id == scope.tenant_id)
            .values(is_active=False, updated_at=datetime.now(UTC))
        )
        record_tenant_audit(
            db,
            scope,
            action="RISK_OVERRIDES_DISABLED",
            resource_type="mt5_profile_risk_override",
            resource_id=scope.tenant_id,
            details={"reason": "plan_downgrade"},
            commit=True,
        )

    def get_effective_risk_settings(self, db: Session, scope: TenantScope, profile_id: int, base_settings: Any) -> Any:
        copy_settings = copy.deepcopy(base_settings)
        tenant_defaults = self.get_tenant_risk_defaults(db, scope)
        if tenant_defaults:
            for field in RISK_FIELDS:
                value = tenant_defaults.get(field)
                if value is not None:
                    setattr(copy_settings, field, value)
            self.apply_symbol_controls(copy_settings, tenant_defaults.get("symbol_volume_json"))
            self.apply_exit_plan(copy_settings, tenant_defaults.get("exit_plan_json"))
            self.apply_auto_trading(copy_settings, tenant_defaults.get("auto_trading_enabled"), tenant_defaults.get("session_filter_json"))
        override = self.get_profile_override(db, scope, profile_id)
        if override:
            for field in RISK_FIELDS:
                value = override.get(field)
                if value is not None:
                    setattr(copy_settings, field, value)
            self.apply_symbol_controls(copy_settings, override.get("symbol_volume_json"))
            self.apply_exit_plan(copy_settings, override.get("exit_plan_json"))
            self.apply_auto_trading(copy_settings, override.get("auto_trading_enabled"), override.get("session_filter_json"))
        return copy_settings

    def get_effective_tenant_risk_settings(self, db: Session, scope: TenantScope, base_settings: Any) -> Any:
        """Return a copy of base settings with tenant-level risk defaults applied."""
        copy_settings = base_settings.model_copy(update={})
        tenant_defaults = self.get_tenant_risk_defaults(db, scope)
        if tenant_defaults:
            for field in RISK_FIELDS:
                value = tenant_defaults.get(field)
                if value is not None:
                    setattr(copy_settings, field, value)
            self.apply_symbol_controls(copy_settings, tenant_defaults.get("symbol_volume_json"))
            self.apply_exit_plan(copy_settings, tenant_defaults.get("exit_plan_json"))
            self.apply_auto_trading(copy_settings, tenant_defaults.get("auto_trading_enabled"), tenant_defaults.get("session_filter_json"))
        return copy_settings
