from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import TenantCommand, TenantEntitlement, TenantRuntimeState
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant


class TenantRuntimeService:
    ALLOWED_COMMANDS = {"RUN_CYCLE", "SET_AUTOMATION", "SET_PAIRS", "SET_VOLUME", "EMERGENCY_HALT"}
    # Finished command receipts stay readable for one day, so the table cannot
    # grow without bound. The newest rows are always kept so the scheduler
    # activity lines (last run, last error) still have a source.
    COMMAND_RETENTION_HOURS = 24
    RECENT_COMMAND_KEEP = 10

    def purge_stale_commands(self, db: Session, scope: TenantScope, now: datetime | None = None) -> int:
        set_database_tenant(db, scope.tenant_id)
        cutoff = (now or datetime.now(UTC)) - timedelta(hours=self.COMMAND_RETENTION_HOURS)
        newest_ids = (
            select(TenantCommand.id)
            .where(TenantCommand.tenant_id == scope.tenant_id)
            .order_by(TenantCommand.created_at.desc(), TenantCommand.id.desc())
            .limit(self.RECENT_COMMAND_KEEP)
        )
        result = db.execute(
            delete(TenantCommand).where(
                TenantCommand.tenant_id == scope.tenant_id,
                TenantCommand.status.in_(("COMPLETED", "FAILED")),
                TenantCommand.created_at < cutoff,
                TenantCommand.id.not_in(newest_ids),
            )
        )
        if result.rowcount:
            db.commit()
        return int(result.rowcount or 0)

    def get_state(self, db: Session, scope: TenantScope) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        if state is None:
            state = TenantRuntimeState(tenant_id=scope.tenant_id, auto_trading_enabled=False, emergency_halt_enabled=False, selected_symbols_json="[]", symbol_volumes_json="{}", version=1)
            db.add(state)
            db.commit()
            db.refresh(state)
        return self._state_with_activity(db, scope, state)

    def _state_with_activity(self, db: Session, scope: TenantScope, state: TenantRuntimeState) -> dict[str, Any]:
        """Runtime state plus this tenant's own last activity (UI-2, gap G10).

        ``last_run`` and ``last_error`` come from the tenant's own command
        rows, never from process-wide bot state, so one tenant can never
        see (or overwrite) another tenant's scheduler line.
        """
        payload = self._state(state)
        recent = db.scalars(
            select(TenantCommand)
            .where(TenantCommand.tenant_id == scope.tenant_id)
            .order_by(TenantCommand.created_at.desc(), TenantCommand.id.desc())
            .limit(10)
        ).all()
        last_run: datetime | None = None
        last_error: str | None = None
        for row in recent:
            finished = row.completed_at or row.created_at
            if last_run is None and finished is not None:
                last_run = finished
            if last_error is None and row.status == "FAILED" and row.error:
                last_error = row.error
            if last_run is not None and last_error is not None:
                break
        payload["last_run"] = last_run.isoformat() if last_run else None
        payload["last_cycle"] = payload["last_run"]
        payload["last_error"] = last_error
        return payload

    def select_profile(self, db: Session, scope: TenantScope, profile_id: int) -> dict[str, Any]:
        self.get_state(db, scope)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        state.active_profile_id = profile_id
        state.auto_trading_enabled = False
        state.version += 1
        state.updated_at = datetime.now(UTC)
        db.add(state)
        db.commit()
        db.refresh(state)
        return self._state_with_activity(db, scope, state)

    def enqueue(self, db: Session, scope: TenantScope, command_type: str, payload: dict[str, Any], idempotency_key: str | None = None) -> dict[str, Any]:
        command_type = command_type.strip().upper()
        if command_type not in self.ALLOWED_COMMANDS:
            raise ValueError("Unsupported tenant runtime command.")
        key = (idempotency_key or str(uuid4())).strip()
        self.purge_stale_commands(db, scope)
        existing = db.scalar(select(TenantCommand).where(TenantCommand.tenant_id == scope.tenant_id, TenantCommand.idempotency_key == key))
        if existing is not None:
            return self._command(existing)
        command = TenantCommand(tenant_id=scope.tenant_id, actor_user_id=int(scope.actor_user_id or 0), command_type=command_type, idempotency_key=key, payload_json=json.dumps(payload, sort_keys=True, default=str), status="QUEUED")
        db.add(command)
        db.commit()
        db.refresh(command)
        record_tenant_audit(db, scope, action=f"TENANT_COMMAND_{command_type}", resource_type="TENANT_COMMAND", resource_id=command.id)
        # SET_PAIRS only changes durable tenant state, so apply it now instead
        # of waiting for the isolated worker. The worker still re-syncs on its
        # next poll, which keeps both paths consistent.
        if command_type == "SET_PAIRS":
            state = db.get(TenantRuntimeState, scope.tenant_id)
            if state is None:
                self.get_state(db, scope)
                state = db.get(TenantRuntimeState, scope.tenant_id)
            symbols = [str(item).strip() for item in payload.get("symbols", []) if str(item).strip()]
            state.selected_symbols_json = json.dumps(symbols)
            state.version += 1
            state.updated_at = datetime.now(UTC)
            db.add(state)
            command.status = "COMPLETED"
            command.result_json = json.dumps(self._state(state), sort_keys=True, default=str)
            command.completed_at = datetime.now(UTC)
            db.add(command)
            db.commit()
            db.refresh(command)
            db.refresh(state)
        return self._command(command)

    def list_commands(self, db: Session, scope: TenantScope, limit: int = 100) -> list[dict[str, Any]]:
        self.purge_stale_commands(db, scope)
        rows = db.scalars(select(TenantCommand).where(TenantCommand.tenant_id == scope.tenant_id).order_by(TenantCommand.created_at.desc(), TenantCommand.id.desc()).limit(min(max(limit, 1), 200))).all()
        return [self._command(row) for row in rows]

    async def process_next(self, db: Session, scope: TenantScope, trading_service: Any) -> dict[str, Any] | None:
        set_database_tenant(db, scope.tenant_id)
        command = db.scalar(select(TenantCommand).where(TenantCommand.tenant_id == scope.tenant_id, TenantCommand.status == "QUEUED").order_by(TenantCommand.created_at, TenantCommand.id).limit(1))
        if command is None:
            return None
        command.status = "CLAIMED"
        db.add(command)
        db.commit()
        payload = json.loads(command.payload_json or "{}")
        try:
            state = db.get(TenantRuntimeState, scope.tenant_id)
            if state is None:
                self.get_state(db, scope)
                state = db.get(TenantRuntimeState, scope.tenant_id)
            if state.emergency_halt_enabled and command.command_type != "EMERGENCY_HALT":
                raise PermissionError("Tenant emergency halt blocks execution commands until it is released.")
            if command.command_type == "RUN_CYCLE":
                result = await self.run_cycle_command(db, scope, state, trading_service, command.id)
            else:
                if command.command_type == "SET_AUTOMATION":
                    state.auto_trading_enabled = bool(payload.get("enabled", False))
                elif command.command_type == "EMERGENCY_HALT":
                    state.emergency_halt_enabled = bool(payload.get("enabled", True))
                    if state.emergency_halt_enabled:
                        state.auto_trading_enabled = False
                elif command.command_type == "SET_PAIRS":
                    symbols = [str(item).strip() for item in payload.get("symbols", []) if str(item).strip()]
                    state.selected_symbols_json = json.dumps(symbols)
                elif command.command_type == "SET_VOLUME":
                    volumes = json.loads(state.symbol_volumes_json or "{}")
                    symbol = str(payload.get("symbol", "")).strip()
                    volume = float(payload.get("volume_lots", 0))
                    if not symbol or volume <= 0:
                        raise ValueError("A symbol and positive volume_lots are required.")
                    volumes[symbol] = volume
                    state.symbol_volumes_json = json.dumps(volumes, sort_keys=True)
                state.version += 1
                state.updated_at = datetime.now(UTC)
                db.add(state)
                result = self._state(state)
            command.status = "COMPLETED"
            command.result_json = json.dumps(result, sort_keys=True, default=str)
            command.completed_at = datetime.now(UTC)
        except Exception as exc:
            command.status = "FAILED"
            command.error = str(exc)[:255]
            command.completed_at = datetime.now(UTC)
        db.add(command)
        db.commit()
        db.refresh(command)
        return self._command(command)

    def live_cycle_symbols(self, db: Session, scope: TenantScope, state: TenantRuntimeState) -> list[str]:
        """The saved pairs a live plan must trade in one command.

        A live account holds a book of pairs, not one pair. A paper account has
        no broker risk, so it keeps the single-cycle behaviour and this method
        returns an empty list for it. A tenant with no entitlement row predates
        plans (the local desktop tenant) and is treated as not live.
        """
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        if entitlement is None or not entitlement.live_execution_allowed:
            return []
        try:
            saved = json.loads(state.selected_symbols_json or "[]")
        except ValueError:
            return []
        symbols: list[str] = []
        for item in saved:
            value = str(item).strip()
            if value and value not in symbols:
                symbols.append(value)
        return symbols

    async def run_cycle_command(
        self,
        db: Session,
        scope: TenantScope,
        state: TenantRuntimeState,
        trading_service: Any,
        command_id: int,
    ) -> dict[str, Any]:
        """Run one cycle per saved pair for a live plan, else one cycle.

        Each pair keeps its own request id and its own symbol lock, the same
        rule the automation loop uses, so two pairs cannot share an execution
        request.
        """
        request_id = f"tenant-command-{command_id}"
        # Advanced per-account auto-trading toggle and session schedule.
        settings = getattr(trading_service, "settings", None)
        if settings is not None:
            try:
                from app.services.risk_overrides import RiskOverrideService

                if not RiskOverrideService.auto_trading_allowed(settings):
                    raise PermissionError("Auto trading is disabled by the account schedule.")
            except PermissionError:
                raise
            except Exception:
                pass
        symbols = self.live_cycle_symbols(db, scope, state)
        if not symbols:
            return await trading_service.run_cycle(db, request_id=request_id, scope=scope)
        if len(symbols) == 1:
            return await trading_service.run_cycle_for_symbol(
                db, symbols[0], request_id=request_id, scope=scope
            )
        results: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        for symbol in symbols:
            try:
                results.append(
                    await trading_service.run_cycle_for_symbol(
                        db, symbol, request_id=f"{request_id}:{symbol}", scope=scope
                    )
                )
            except Exception as exc:
                errors[symbol] = str(exc)
        return {"mode": "multi-symbol", "symbols": symbols, "results": results, "errors": errors}

    def get_favorite_symbols(self, db: Session, scope: TenantScope) -> list[str]:
        self.get_state(db, scope)
        set_database_tenant(db, scope.tenant_id)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        return json.loads((state.favorite_symbols_json if state is not None else None) or "[]")

    def set_favorite_symbols(self, db: Session, scope: TenantScope, symbols: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in symbols:
            value = str(item).strip()
            if value and value not in seen:
                seen.add(value)
                cleaned.append(value)
        self.get_state(db, scope)
        set_database_tenant(db, scope.tenant_id)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        state.favorite_symbols_json = json.dumps(cleaned)
        state.updated_at = datetime.now(UTC)
        db.add(state)
        db.commit()
        db.refresh(state)
        return cleaned

    def get_fvg_sell_setup_enabled(self, db: Session, scope: TenantScope) -> bool:
        """Return this tenant's FVG sell setup condition switch."""
        self.get_state(db, scope)
        set_database_tenant(db, scope.tenant_id)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        return bool(state.fvg_sell_setup_enabled) if state is not None else False

    def set_fvg_sell_setup_enabled(self, db: Session, scope: TenantScope, enabled: bool) -> bool:
        """Save this tenant's FVG sell setup condition switch."""
        self.get_state(db, scope)
        set_database_tenant(db, scope.tenant_id)
        state = db.get(TenantRuntimeState, scope.tenant_id)
        state.fvg_sell_setup_enabled = bool(enabled)
        state.version += 1
        state.updated_at = datetime.now(UTC)
        db.add(state)
        db.commit()
        db.refresh(state)
        return bool(state.fvg_sell_setup_enabled)

    @staticmethod
    def _state(state: TenantRuntimeState) -> dict[str, Any]:
        return {"active_profile_id": state.active_profile_id, "auto_trading_enabled": state.auto_trading_enabled, "emergency_halt_enabled": state.emergency_halt_enabled, "selected_symbols": json.loads(state.selected_symbols_json or "[]"), "symbol_volumes": json.loads(state.symbol_volumes_json or "{}"), "favorite_symbols": json.loads(state.favorite_symbols_json or "[]"), "fvg_sell_setup_enabled": bool(state.fvg_sell_setup_enabled), "version": state.version, "updated_at": state.updated_at.isoformat() if state.updated_at else None}

    def schedule_due_cycles(
        self,
        db: Session,
        *,
        now: datetime | None = None,
        interval_seconds: int = 300,
    ) -> list[int]:
        """Enqueue RUN_CYCLE commands for tenants that are due to run.

        A tenant runs only when automation is on, the tenant is active, the
        plan allows live execution, and no emergency halt is active. A tenant
        with a queued or claimed RUN_CYCLE is skipped so work cannot pile up.
        """
        current = now or datetime.now(UTC)
        bucket = int(current.timestamp() // max(1, int(interval_seconds)))
        enqueued: list[int] = []
        try:
            from app.models import Tenant, TenantEntitlement

            states = db.scalars(
                select(TenantRuntimeState).where(TenantRuntimeState.auto_trading_enabled.is_(True))
            ).all()
        except Exception:
            return enqueued
        for state in states:
            tenant_id = str(state.tenant_id)
            if state.emergency_halt_enabled:
                continue
            tenant = db.get(Tenant, tenant_id)
            if tenant is None or getattr(tenant, "status", None) != "ACTIVE":
                continue
            entitlement = db.get(TenantEntitlement, tenant_id)
            if entitlement is None or not getattr(entitlement, "live_execution_allowed", False):
                continue
            pending = db.scalar(
                select(TenantCommand).where(
                    TenantCommand.tenant_id == tenant_id,
                    TenantCommand.command_type == "RUN_CYCLE",
                    TenantCommand.status.in_("QUEUED", "CLAIMED"),
                )
            )
            if pending is not None:
                continue
            try:
                set_database_tenant(db, tenant_id)
                scope = TenantScope(tenant_id=tenant_id, actor_user_id=0)
                receipt = self.enqueue(
                    db,
                    scope,
                    "RUN_CYCLE",
                    {},
                    idempotency_key=f"scheduled-run-cycle:{tenant_id}:{bucket}",
                )
                command_id = receipt.get("id") if isinstance(receipt, dict) else None
                if command_id is not None:
                    enqueued.append(int(command_id))
            except Exception:
                continue
        return enqueued

    # Backwards-friendly aliases.
    def enqueue_due_cycles(self, db: Session, *args: Any, **kwargs: Any) -> list[int]:
        return self.schedule_due_cycles(db, *args, **kwargs)

    def schedule_tenant_cycles(self, db: Session, *args: Any, **kwargs: Any) -> list[int]:
        return self.schedule_due_cycles(db, *args, **kwargs)

    @staticmethod
    def fvg_sell_setup_enabled_for_tenant(db: Session, tenant_id: str) -> bool:
        """Read one tenant's switch without creating a state row."""
        set_database_tenant(db, tenant_id)
        state = db.get(TenantRuntimeState, tenant_id)
        return bool(state.fvg_sell_setup_enabled) if state is not None else False

    @staticmethod
    def _command(command: TenantCommand) -> dict[str, Any]:
        return {"id": command.id, "command_type": command.command_type, "status": command.status, "payload": json.loads(command.payload_json or "{}"), "result": json.loads(command.result_json) if command.result_json else None, "error": command.error, "created_at": command.created_at.isoformat() if command.created_at else None, "completed_at": command.completed_at.isoformat() if command.completed_at else None}
