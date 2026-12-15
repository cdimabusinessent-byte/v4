"""Per-tenant strategy configs (TODO item 14, Step 5).

Two tracks per tenant (agreed design, 2026-12-15):

* ``beacon_default`` - Beacon's own strategy set. One active row per tenant.
  It is locked: the user cannot edit, deactivate, or delete it.
* ``user_paper`` - a user strategy config for the paper ledger. It holds
  exactly one catalog strategy. A tenant can save many, but only one may be
  active at a time: making a second one active switches the first off in the
  same transaction. Making one active in paper never changes the Beacon
  default track. Inactive configs make no new paper trades; their open paper
  trades stay open under the old config until they close.

Governance rule for now: user paper configs may use any strategy name in the
catalog. Platform strategy governance stays on the Beacon default live track.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.strategy.engine import normalize_strategy_parameters, strategy_catalog_names
from app.models import PaperAccount, StrategyConfig
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

BEACON_DEFAULT_NAME = "Beacon default"
MAX_NAME_LENGTH = 120


class StrategyConfigError(ValueError):
    """A strategy config request cannot be done."""


def _locked_error() -> StrategyConfigError:
    return StrategyConfigError("The Beacon default strategy config is locked.")


class StrategyConfigService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings

    def list_configs(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        set_database_tenant(db, scope.tenant_id)
        rows = db.scalars(
            select(StrategyConfig).where(StrategyConfig.tenant_id == scope.tenant_id)
        ).all()
        ordered = sorted(rows, key=lambda row: (0 if row.track == StrategyConfig.TRACK_BEACON_DEFAULT else 1, row.id))
        return [self.serialize(row) for row in ordered]

    def get_config(self, db: Session, scope: TenantScope, config_id: int) -> StrategyConfig:
        set_database_tenant(db, scope.tenant_id)
        config = db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.id == config_id,
                StrategyConfig.tenant_id == scope.tenant_id,
            )
        )
        if config is None:
            raise StrategyConfigError("Strategy config not found.")
        return config

    def get_active_beacon_default(self, db: Session, scope: TenantScope) -> StrategyConfig | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.tenant_id == scope.tenant_id,
                StrategyConfig.track == StrategyConfig.TRACK_BEACON_DEFAULT,
                StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
            )
        )

    def get_active_user_paper_config(
        self, db: Session, scope: TenantScope
    ) -> StrategyConfig | None:
        """Return the tenant's one active user paper config, or None."""
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.tenant_id == scope.tenant_id,
                StrategyConfig.track == StrategyConfig.TRACK_USER_PAPER,
                StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
            )
        )

    def ensure_beacon_default(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        """Return the active Beacon default config, creating or reactivating it when needed."""
        set_database_tenant(db, scope.tenant_id)
        active = self.get_active_beacon_default(db, scope)
        if active is not None:
            return self.serialize(active)

        rows = db.scalars(
            select(StrategyConfig)
            .where(
                StrategyConfig.tenant_id == scope.tenant_id,
                StrategyConfig.track == StrategyConfig.TRACK_BEACON_DEFAULT,
            )
            .order_by(StrategyConfig.id.asc())
        ).all()
        now = datetime.now(UTC)
        if rows:
            config = rows[0]
            config.status = StrategyConfig.STATUS_ACTIVE
            config.updated_at = now
            db.add(config)
            db.commit()
            db.refresh(config)
            record_tenant_audit(
                db,
                scope,
                action="STRATEGY_CONFIG_ACTIVATED",
                resource_type="STRATEGY_CONFIG",
                resource_id=config.id,
                details={"track": StrategyConfig.TRACK_BEACON_DEFAULT},
            )
            return self.serialize(config)

        names = self._default_strategy_names()
        config = StrategyConfig(
            tenant_id=scope.tenant_id,
            name=BEACON_DEFAULT_NAME,
            track=StrategyConfig.TRACK_BEACON_DEFAULT,
            status=StrategyConfig.STATUS_ACTIVE,
            strategy_names=json.dumps(names),
            parameters_json="{}",
            version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(config)
        try:
            db.commit()
        except Exception as exc:
            db.rollback()
            raise StrategyConfigError("Could not create the Beacon default strategy config.") from exc
        db.refresh(config)
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_CREATED",
            resource_type="STRATEGY_CONFIG",
            resource_id=config.id,
            details={"track": StrategyConfig.TRACK_BEACON_DEFAULT},
        )
        return self.serialize(config)

    def create_user_paper_config(
        self,
        db: Session,
        scope: TenantScope,
        *,
        name: str,
        strategy_names: list[str],
        parameters: dict[str, Any] | None = None,
        active: bool = True,
    ) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        clean_name = self._validate_name(name)
        self._ensure_name_free(db, scope.tenant_id, clean_name)
        clean_names = self._validate_strategy_names(strategy_names, single=True)
        clean_parameters = self._validate_parameters(parameters, clean_names)
        switched_off_ids: list[int] = []
        if active:
            # One active user paper config at a time: switch the old one off
            # first, in the same transaction as the new active row.
            switched_off_ids = self._switch_off_other_active_user_configs(db, scope.tenant_id)
        now = datetime.now(UTC)
        config = StrategyConfig(
            tenant_id=scope.tenant_id,
            name=clean_name,
            track=StrategyConfig.TRACK_USER_PAPER,
            status=StrategyConfig.STATUS_ACTIVE if active else StrategyConfig.STATUS_INACTIVE,
            strategy_names=json.dumps(clean_names),
            parameters_json=json.dumps(clean_parameters),
            version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(config)
        db.commit()
        db.refresh(config)
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_CREATED",
            resource_type="STRATEGY_CONFIG",
            resource_id=config.id,
            details={"track": StrategyConfig.TRACK_USER_PAPER},
        )
        for switched_off_id in switched_off_ids:
            record_tenant_audit(
                db,
                scope,
                action="STRATEGY_CONFIG_DEACTIVATED",
                resource_type="STRATEGY_CONFIG",
                resource_id=switched_off_id,
                details={"track": StrategyConfig.TRACK_USER_PAPER, "reason": "replaced_by_active_config"},
            )
        return self.serialize(config)

    def update_user_paper_config(
        self,
        db: Session,
        scope: TenantScope,
        config_id: int,
        *,
        name: str | None = None,
        strategy_names: list[str] | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        config = self._get_unlocked_config(db, scope, config_id)
        if name is not None:
            clean_name = self._validate_name(name)
            self._ensure_name_free(db, scope.tenant_id, clean_name, exclude_id=config.id)
            config.name = clean_name
        if strategy_names is not None:
            config.strategy_names = json.dumps(self._validate_strategy_names(strategy_names, single=True))
        current_names = json.loads(config.strategy_names or "[]")
        if parameters is not None:
            config.parameters_json = json.dumps(self._validate_parameters(parameters, current_names))
        else:
            # A shorter strategy list must not keep parameters for removed strategies.
            current_parameters = json.loads(config.parameters_json or "{}")
            config.parameters_json = json.dumps(self._validate_parameters(current_parameters, current_names))
        config.version += 1
        config.updated_at = datetime.now(UTC)
        db.add(config)
        db.commit()
        db.refresh(config)
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_UPDATED",
            resource_type="STRATEGY_CONFIG",
            resource_id=config.id,
            details={"track": config.track, "version": config.version},
        )
        return self.serialize(config)

    def set_user_config_active(
        self, db: Session, scope: TenantScope, config_id: int, *, active: bool
    ) -> dict[str, Any]:
        config = self._get_unlocked_config(db, scope, config_id)
        target = StrategyConfig.STATUS_ACTIVE if active else StrategyConfig.STATUS_INACTIVE
        switched_off_ids: list[int] = []
        if active and config.status != target:
            switched_off_ids = self._switch_off_other_active_user_configs(
                db, scope.tenant_id, exclude_id=config.id
            )
        if config.status != target:
            config.status = target
            config.updated_at = datetime.now(UTC)
            db.add(config)
            db.commit()
            db.refresh(config)
            record_tenant_audit(
                db,
                scope,
                action="STRATEGY_CONFIG_ACTIVATED" if active else "STRATEGY_CONFIG_DEACTIVATED",
                resource_type="STRATEGY_CONFIG",
                resource_id=config.id,
                details={"track": config.track},
            )
            for switched_off_id in switched_off_ids:
                record_tenant_audit(
                    db,
                    scope,
                    action="STRATEGY_CONFIG_DEACTIVATED",
                    resource_type="STRATEGY_CONFIG",
                    resource_id=switched_off_id,
                    details={"track": config.track, "reason": "replaced_by_active_config"},
                )
        return self.serialize(config)

    def delete_user_paper_config(self, db: Session, scope: TenantScope, config_id: int) -> None:
        config = self._get_unlocked_config(db, scope, config_id)
        account = db.scalar(select(PaperAccount).where(PaperAccount.strategy_config_id == config.id))
        if account is not None:
            raise StrategyConfigError("This strategy config has a paper account. Remove the paper account first.")
        db.delete(config)
        db.commit()
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_DELETED",
            resource_type="STRATEGY_CONFIG",
            resource_id=config_id,
            details={"track": config.track},
        )

    @staticmethod
    def _switch_off_other_active_user_configs(
        db: Session, tenant_id: str, *, exclude_id: int | None = None
    ) -> list[int]:
        """Set every other active user paper config inactive. Caller commits."""
        statement = select(StrategyConfig).where(
            StrategyConfig.tenant_id == tenant_id,
            StrategyConfig.track == StrategyConfig.TRACK_USER_PAPER,
            StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
        )
        if exclude_id is not None:
            statement = statement.where(StrategyConfig.id != exclude_id)
        now = datetime.now(UTC)
        switched_off_ids: list[int] = []
        for row in db.scalars(statement).all():
            row.status = StrategyConfig.STATUS_INACTIVE
            row.updated_at = now
            db.add(row)
            switched_off_ids.append(row.id)
        if switched_off_ids:
            db.flush()
        return switched_off_ids

    def _get_unlocked_config(self, db: Session, scope: TenantScope, config_id: int) -> StrategyConfig:
        config = self.get_config(db, scope, config_id)
        if config.track != StrategyConfig.TRACK_USER_PAPER:
            raise _locked_error()
        return config

    def _default_strategy_names(self) -> list[str]:
        catalog = strategy_catalog_names()
        if self.settings is not None:
            configured = [name for name in self.settings.effective_enabled_strategies if name in catalog]
            if configured:
                return configured
        return catalog

    @staticmethod
    def _validate_name(name: str) -> str:
        clean = str(name or "").strip()
        if not clean:
            raise StrategyConfigError("A strategy config name is required.")
        if len(clean) > MAX_NAME_LENGTH:
            raise StrategyConfigError(f"The strategy config name must be {MAX_NAME_LENGTH} characters or fewer.")
        if clean.casefold() == BEACON_DEFAULT_NAME.casefold():
            raise StrategyConfigError("The name 'Beacon default' is reserved.")
        return clean

    @staticmethod
    def _validate_strategy_names(strategy_names: list[str], *, single: bool = False) -> list[str]:
        if not isinstance(strategy_names, (list, tuple)):
            raise StrategyConfigError("Strategy names must be a list.")
        catalog = set(strategy_catalog_names())
        clean: list[str] = []
        for raw in strategy_names:
            name = str(raw or "").strip()
            if not name:
                continue
            if name not in catalog:
                raise StrategyConfigError(f"Unknown strategy: {name}")
            if name not in clean:
                clean.append(name)
        if not clean:
            raise StrategyConfigError("Select at least one strategy.")
        if single and len(clean) != 1:
            raise StrategyConfigError(
                "A user paper strategy config must hold exactly one strategy. "
                "Pick one strategy from the catalog; the full strategy set stays on the Beacon default."
            )
        return clean

    @staticmethod
    def _validate_parameters(parameters: dict[str, Any] | None, strategy_names: list[str]) -> dict[str, dict[str, float]]:
        try:
            normalized = normalize_strategy_parameters(parameters)
        except ValueError as exc:
            raise StrategyConfigError(str(exc)) from exc
        allowed = set(strategy_names)
        not_selected = [name for name in normalized if name not in allowed]
        if not_selected:
            raise StrategyConfigError(
                f"Parameters given for strategies that are not selected: {', '.join(not_selected)}."
            )
        return normalized

    @staticmethod
    def _ensure_name_free(db: Session, tenant_id: str, name: str, exclude_id: int | None = None) -> None:
        statement = select(StrategyConfig).where(
            StrategyConfig.tenant_id == tenant_id,
            StrategyConfig.name == name,
        )
        if exclude_id is not None:
            statement = statement.where(StrategyConfig.id != exclude_id)
        if db.scalar(statement) is not None:
            raise StrategyConfigError("A strategy config with this name already exists.")

    @staticmethod
    def serialize(config: StrategyConfig) -> dict[str, Any]:
        try:
            strategy_names = json.loads(config.strategy_names or "[]")
        except ValueError:
            strategy_names = []
        try:
            parameters = json.loads(config.parameters_json or "{}")
        except ValueError:
            parameters = {}
        locked = config.track == StrategyConfig.TRACK_BEACON_DEFAULT
        payload: dict[str, Any] = {
            "id": config.id,
            "tenant_id": config.tenant_id,
            "name": config.name,
            "track": config.track,
            "status": config.status,
            "strategy_names": strategy_names,
            "parameters": parameters,
            "version": int(config.version),
            "locked": locked,
            "simulated": config.track == StrategyConfig.TRACK_USER_PAPER,
            "created_at": config.created_at.isoformat() if config.created_at else None,
            "updated_at": config.updated_at.isoformat() if config.updated_at else None,
        }
        if config.track == StrategyConfig.TRACK_USER_PAPER:
            payload["disclaimer"] = PAPER_DISCLAIMER
        return payload
