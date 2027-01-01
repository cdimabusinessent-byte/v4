"""Per-tenant strategy configs (TODO item 14, Step 5; item 21, Phase 2).

Three tracks per tenant (agreed design, 2026-12-15; user live added 2027-01-01):

* ``beacon_default`` - Beacon's own strategy set. One active row per tenant.
  It is locked: the user cannot edit, deactivate, or delete it.
* ``user_paper`` - a user strategy config for the paper ledger. It holds
  exactly one catalog strategy. A tenant can save many, but only one may be
  active at a time: making a second one active switches the first off in the
  same transaction. Making one active in paper never changes the Beacon
  default track. Inactive configs make no new paper trades; their open paper
  trades stay open under the old config until they close.
* ``user_live`` - a paid user strategy config bound to one MT5 profile
  (docs/USER_STRATEGY_ON_MT5_PLAN.md, Phase 2). It holds exactly one catalog
  strategy. Create and update need the plan gate; activation also needs an
  MT5 profile owned by the tenant, a verified account, and no other active
  user live config on that profile. Deactivation is always allowed so a
  downgraded or expired tenant can turn a live config off.

Governance rule for now: user configs may use any strategy name in the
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
from app.models import ExecutionRequest, Mt5ExecutionJob, Mt5Profile, PaperAccount, StrategyConfig, Trade
from app.services.entitlements import require_user_live_strategy
from app.services.paper_ledger import PAPER_DISCLAIMER
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

BEACON_DEFAULT_NAME = "Beacon default"
MAX_NAME_LENGTH = 120


class StrategyConfigError(ValueError):
    """A strategy config request cannot be done."""


def _locked_error() -> StrategyConfigError:
    return StrategyConfigError("The Beacon default strategy config is locked.")


def _block_queued_live_orders_for_configs(
    db: Session,
    tenant_id: str,
    config_ids: list[int],
    *,
    reason: str,
) -> list[int]:
    """Cancel queued MT5 jobs that belong to the given user live configs.

    Called when a user live config is turned off (downgrade, cancellation, or
    manual deactivation). The caller commits. Writes one audit event per
    blocked job. Returns the blocked job ids.
    """
    if not config_ids:
        return []
    set_database_tenant(db, tenant_id)
    scope = TenantScope(tenant_id=tenant_id)
    now = datetime.now(UTC)
    config_set = {int(item) for item in config_ids}
    jobs = db.scalars(
        select(Mt5ExecutionJob).where(
            Mt5ExecutionJob.tenant_id == tenant_id,
            Mt5ExecutionJob.status == "QUEUED",
        )
    ).all()
    blocked: list[int] = []
    for job in jobs:
        # Only entry orders are blocked. Position-closing exits (SELL,
        # CLOSE_LONG, AMEND_PROTECTION) stay allowed so open risk can be closed.
        if str(job.action or "").upper() != "BUY":
            continue
        request = None
        config_id: int | None = None
        if job.execution_request_id is not None:
            request = db.scalar(
                select(ExecutionRequest).where(
                    ExecutionRequest.id == job.execution_request_id,
                    ExecutionRequest.tenant_id == tenant_id,
                )
            )
            if request is not None and request.strategy_config_id is not None:
                config_id = int(request.strategy_config_id)
        trade = db.scalar(
            select(Trade).where(
                Trade.tenant_id == tenant_id,
                Trade.exchange_order_id == f"queue-job-{job.id}",
            ).limit(1)
        )
        if config_id is None and trade is not None and trade.strategy_config_id is not None:
            config_id = int(trade.strategy_config_id)
        if config_id not in config_set:
            continue
        error = f"Blocked: live strategy stopped ({reason})."[:255]
        job.status = "CANCELLED"
        job.error = error
        job.completed_at = now
        db.add(job)
        if request is not None:
            request.status = "FAILED"
            request.error = error
            request.completed_at = now
            db.add(request)
        if trade is not None:
            trade.status = "FAILED"
            trade.reconciliation_status = "FAILED"
            trade.notes = f"{trade.notes or ''} | queue_cancelled={reason}".strip(" |")
            db.add(trade)
        record_tenant_audit(
            db,
            scope,
            action="MT5_ORDER_BLOCKED",
            resource_type="MT5_EXECUTION_JOB",
            resource_id=job.id,
            details={
                "strategy_config_id": config_id,
                "profile_id": job.profile_id,
                "reason": reason,
            },
            commit=False,
        )
        blocked.append(int(job.id))
    if blocked:
        db.flush()
    return blocked


def _notify_user_live_stopped(
    db: Session,
    tenant_id: str,
    *,
    title: str,
    body: str,
) -> None:
    from app.services.notifications import notify

    notify(db, tenant_id, title, body, kind="BILLING")


def deactivate_user_live_configs_for_tenant(
    db: Session,
    tenant_id: str,
    *,
    reason: str = "plan_downgrade",
) -> list[int]:
    """Deactivate every active user_live config for one tenant and write audit.

    Called when the plan no longer permits live execution (downgrade,
    cancellation, expired trial, or read-only status). The caller commits.
    Returns the ids of the configs that were deactivated.
    """
    set_database_tenant(db, tenant_id)
    rows = db.scalars(
        select(StrategyConfig).where(
            StrategyConfig.tenant_id == tenant_id,
            StrategyConfig.track == StrategyConfig.TRACK_USER_LIVE,
            StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
        )
    ).all()
    if not rows:
        return []
    clean_reason = str(reason or "plan_downgrade").strip()[:255] or "plan_downgrade"
    now = datetime.now(UTC)
    scope = TenantScope(tenant_id=tenant_id)
    for row in rows:
        row.status = StrategyConfig.STATUS_INACTIVE
        row.live_disabled_reason = clean_reason
        row.updated_at = now
        db.add(row)
    db.flush()
    deactivated: list[int] = []
    for row in rows:
        deactivated.append(row.id)
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_DEACTIVATED",
            resource_type="STRATEGY_CONFIG",
            resource_id=row.id,
            details={
                "track": StrategyConfig.TRACK_USER_LIVE,
                "mt5_profile_id": row.mt5_profile_id,
                "reason": clean_reason,
                "trigger": "plan_change",
            },
            commit=False,
        )
    blocked = _block_queued_live_orders_for_configs(
        db, tenant_id, deactivated, reason=clean_reason
    )
    body = f"Your plan changed ({clean_reason}). {len(deactivated)} live strategy config(s) were turned off."
    if blocked:
        body += f" {len(blocked)} queued live order(s) were cancelled."
    body += " Open Strategies to review."
    _notify_user_live_stopped(db, tenant_id, title="Live strategy stopped", body=body)
    return deactivated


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

    def get_active_user_live_config(
        self, db: Session, scope: TenantScope, profile_id: int
    ) -> StrategyConfig | None:
        """Return the active user live config bound to one profile, or None."""
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(
            select(StrategyConfig).where(
                StrategyConfig.tenant_id == scope.tenant_id,
                StrategyConfig.track == StrategyConfig.TRACK_USER_LIVE,
                StrategyConfig.status == StrategyConfig.STATUS_ACTIVE,
                StrategyConfig.mt5_profile_id == profile_id,
            )
        )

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

    def create_user_live_config(
        self,
        db: Session,
        scope: TenantScope,
        *,
        name: str,
        strategy_names: list[str],
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Save a paid user live config. New rows start inactive; activate binds the profile."""
        set_database_tenant(db, scope.tenant_id)
        require_user_live_strategy(db, scope)
        clean_name = self._validate_name(name)
        self._ensure_name_free(db, scope.tenant_id, clean_name)
        clean_names = self._validate_strategy_names(strategy_names, single=True, track="live")
        clean_parameters = self._validate_parameters(parameters, clean_names)
        now = datetime.now(UTC)
        config = StrategyConfig(
            tenant_id=scope.tenant_id,
            name=clean_name,
            track=StrategyConfig.TRACK_USER_LIVE,
            status=StrategyConfig.STATUS_INACTIVE,
            strategy_names=json.dumps(clean_names),
            parameters_json=json.dumps(clean_parameters),
            mt5_profile_id=None,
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
            details={"track": StrategyConfig.TRACK_USER_LIVE},
        )
        return self.serialize(config)

    def update_user_live_config(
        self,
        db: Session,
        scope: TenantScope,
        config_id: int,
        *,
        name: str | None = None,
        strategy_names: list[str] | None = None,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Edit a saved user live config. Needs the plan gate."""
        set_database_tenant(db, scope.tenant_id)
        require_user_live_strategy(db, scope)
        config = self._get_user_live_config(db, scope, config_id)
        if name is not None:
            clean_name = self._validate_name(name)
            self._ensure_name_free(db, scope.tenant_id, clean_name, exclude_id=config.id)
            config.name = clean_name
        if strategy_names is not None:
            config.strategy_names = json.dumps(
                self._validate_strategy_names(strategy_names, single=True, track="live")
            )
        current_names = json.loads(config.strategy_names or "[]")
        if parameters is not None:
            config.parameters_json = json.dumps(self._validate_parameters(parameters, current_names))
        else:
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
            details={"track": StrategyConfig.TRACK_USER_LIVE, "version": config.version},
        )
        return self.serialize(config)

    def activate_user_live_config(
        self,
        db: Session,
        scope: TenantScope,
        config_id: int,
        profile_id: int,
    ) -> dict[str, Any]:
        """Bind one user live config to one verified tenant profile and make it active."""
        set_database_tenant(db, scope.tenant_id)
        require_user_live_strategy(db, scope)
        config = self._get_user_live_config(db, scope, config_id)
        profile = self._require_owned_profile(db, scope, profile_id)
        self._require_verified_profile(profile)
        existing = self.get_active_user_live_config(db, scope, profile.id)
        if existing is not None and existing.id != config.id:
            raise StrategyConfigError(
                f"MT5 profile '{profile.label}' already runs an active user live strategy config: "
                f"{existing.name}. Deactivate it first."
            )
        if config.status == StrategyConfig.STATUS_ACTIVE and config.mt5_profile_id == profile.id:
            return self.serialize(config)
        now = datetime.now(UTC)
        config.status = StrategyConfig.STATUS_ACTIVE
        config.mt5_profile_id = profile.id
        config.live_enabled_at = now
        config.live_disabled_reason = None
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
            details={"track": StrategyConfig.TRACK_USER_LIVE, "mt5_profile_id": profile.id},
        )
        return self.serialize(config)

    def deactivate_user_live_config(
        self,
        db: Session,
        scope: TenantScope,
        config_id: int,
        *,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Turn a user live config off. Always allowed, even after a plan downgrade."""
        set_database_tenant(db, scope.tenant_id)
        config = self._get_user_live_config(db, scope, config_id)
        if config.status != StrategyConfig.STATUS_ACTIVE:
            return self.serialize(config)
        clean_reason = (reason or "Deactivated by the user").strip()[:255] or "Deactivated by the user"
        now = datetime.now(UTC)
        config.status = StrategyConfig.STATUS_INACTIVE
        config.live_disabled_reason = clean_reason
        config.updated_at = now
        db.add(config)
        db.commit()
        db.refresh(config)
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
            },
        )
        blocked = _block_queued_live_orders_for_configs(
            db, scope.tenant_id, [config.id], reason=clean_reason
        )
        body = "Your live strategy was turned off."
        if blocked:
            body += f" {len(blocked)} queued live order(s) were cancelled."
        _notify_user_live_stopped(db, scope.tenant_id, title="Live strategy deactivated", body=body)
        db.commit()
        return self.serialize(config)

    def delete_user_live_config(self, db: Session, scope: TenantScope, config_id: int) -> None:
        """Delete an inactive user live config that has no trade history."""
        set_database_tenant(db, scope.tenant_id)
        config = self._get_user_live_config(db, scope, config_id)
        if config.status == StrategyConfig.STATUS_ACTIVE:
            raise StrategyConfigError("Deactivate this live strategy before you delete it.")
        used_trade = db.scalar(
            select(Trade.id)
            .where(
                Trade.tenant_id == scope.tenant_id,
                Trade.strategy_config_id == config.id,
            )
            .limit(1)
        )
        used_request = db.scalar(
            select(ExecutionRequest.id)
            .where(
                ExecutionRequest.tenant_id == scope.tenant_id,
                ExecutionRequest.strategy_config_id == config.id,
            )
            .limit(1)
        )
        if used_trade is not None or used_request is not None:
            raise StrategyConfigError(
                "This live strategy has trade history. Keep it saved and inactive."
            )
        db.delete(config)
        db.commit()
        record_tenant_audit(
            db,
            scope,
            action="STRATEGY_CONFIG_DELETED",
            resource_type="STRATEGY_CONFIG",
            resource_id=config_id,
            details={"track": StrategyConfig.TRACK_USER_LIVE},
        )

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

    def _get_user_live_config(self, db: Session, scope: TenantScope, config_id: int) -> StrategyConfig:
        config = self.get_config(db, scope, config_id)
        if config.track == StrategyConfig.TRACK_BEACON_DEFAULT:
            raise _locked_error()
        if config.track != StrategyConfig.TRACK_USER_LIVE:
            raise StrategyConfigError("This strategy config is not a user live config.")
        return config

    @staticmethod
    def _require_owned_profile(db: Session, scope: TenantScope, profile_id: int) -> Mt5Profile:
        profile = db.scalar(
            select(Mt5Profile).where(
                Mt5Profile.id == profile_id,
                Mt5Profile.tenant_id == scope.tenant_id,
            )
        )
        if profile is None:
            raise StrategyConfigError("MT5 profile not found for this tenant.")
        return profile

    @staticmethod
    def _require_verified_profile(profile: Mt5Profile) -> None:
        verified_server = (profile.verified_server or "").strip()
        if (
            profile.last_connection_ok is not True
            or profile.verified_trade_mode is None
            or profile.verified_login is None
            or not verified_server
            or int(profile.verified_login) != int(profile.login)
            or verified_server != (profile.server or "").strip()
        ):
            raise StrategyConfigError(
                "Test the MT5 profile connection again before you activate a user live strategy. "
                "The account is not verified."
            )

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
    def _validate_strategy_names(
        strategy_names: list[str], *, single: bool = False, track: str = "paper"
    ) -> list[str]:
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
                f"A user {track} strategy config must hold exactly one strategy. "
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
        if config.track == StrategyConfig.TRACK_USER_LIVE:
            payload["mt5_profile_id"] = config.mt5_profile_id
            payload["live_enabled_at"] = config.live_enabled_at.isoformat() if config.live_enabled_at else None
            payload["live_disabled_reason"] = config.live_disabled_reason
        return payload
