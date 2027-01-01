"""Per-profile risk and control overrides for advanced traders."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Mt5Profile, Mt5ProfileRiskOverride, TenantRiskDefault
from app.services.entitlements import require_advanced_customization
from app.services.tenancy import TenantScope, record_tenant_audit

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
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "updated_by", "is_active"]}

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
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "is_active", "updated_by"]}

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
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "updated_by", "is_active"]}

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
                json.dumps(payload["exit_plan_json"])
                cleaned["exit_plan_json"] = payload["exit_plan_json"] if isinstance(payload["exit_plan_json"], str) else json.dumps(payload["exit_plan_json"])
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
        return cleaned

    @staticmethod
    def apply_symbol_controls(settings: Any, symbol_volume_json: Any) -> None:
        """Narrow the profile symbol list using a per-symbol volume map.

        A value of ``0`` (or ``false``) disables the symbol. ``null`` keeps it
        enabled with the default volume. Unknown symbols are left untouched.
        """
        if not symbol_volume_json:
            return
        try:
            parsed = json.loads(symbol_volume_json) if isinstance(symbol_volume_json, str) else symbol_volume_json
        except (json.JSONDecodeError, TypeError):
            return
        if not isinstance(parsed, dict):
            return
        current = [item.strip() for item in str(getattr(settings, "mt5_symbols", "")).split(",") if item.strip()]
        if not current:
            current = [str(getattr(settings, "mt5_symbol", "")).strip()] if getattr(settings, "mt5_symbol", None) else []
            current = [item for item in current if item]
        enabled: list[str] = []
        for symbol in current:
            if symbol in parsed:
                value = parsed[symbol]
                if value is False or value == 0:
                    continue
            enabled.append(symbol)
        if enabled and enabled != current:
            settings.mt5_symbols = ",".join(enabled)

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
        return {field: getattr(row, field) for field in RISK_FIELDS + ["exit_plan_json", "symbol_volume_json", "is_active", "updated_by"]}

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
        override = self.get_profile_override(db, scope, profile_id)
        if override:
            for field in RISK_FIELDS:
                value = override.get(field)
                if value is not None:
                    setattr(copy_settings, field, value)
            self.apply_symbol_controls(copy_settings, override.get("symbol_volume_json"))
        return copy_settings
