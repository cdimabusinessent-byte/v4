from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import tenant_transaction
from app.models import ExecutionRequest, Mt5ExecutionJob, Mt5Profile, Mt5WorkerLease, SignalJournal, StrategyConfig, Trade
from app.services.mt5 import Mt5TradingClient
from app.services.mt5_profiles import Mt5ProfileService
from app.services.risk_controls import EmergencyStopService
from app.services.position_management import ManagementAction, PositionManagementService
from app.services.strategy_attribution import StrategyAttributionService
from app.services.trade_accounting import TradeAccountingService
from app.services.execution_costs import ExecutionCostService
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.strategy_runtime import (
    enforce_user_live_order_gate,
    get_profile_user_live_config,
)
from app.services.tenancy import (
    TenantScope,
    require_entitlement,
    require_live_execution,
    require_verified_demo_account,
    set_database_tenant,
)


class Mt5ExecutionService:
    def __init__(
        self,
        settings: Settings,
        mt5_client: Any | None = None,
        mt5_client_factory: type[Mt5TradingClient] = Mt5TradingClient,
        worker_lease_service: Mt5WorkerLeaseService | None = None,
    ):
        self.settings = settings
        self.mt5 = mt5_client or mt5_client_factory(settings)
        self.mt5_client_factory = mt5_client_factory
        self.emergency_stop = EmergencyStopService()
        self.position_management = PositionManagementService(settings)
        self.strategy_attribution = StrategyAttributionService()
        self.worker_lease_service = worker_lease_service or Mt5WorkerLeaseService(settings.saas_worker_lease_seconds)

    @property
    def execution_mode(self) -> str:
        return self.settings.effective_mt5_execution_mode

    async def place_market_buy(
        self,
        db: Session,
        symbol: str,
        volume: Decimal,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str | None = None,
        owner_id: str | None = None,
        signal_symbol: str | None = None,
        execution_request_id: int | None = None,
    ) -> dict[str, Any]:
        if self.execution_mode == "direct":
            await self._enforce_direct_user_live_gate(db, owner_id)
            result = await self.mt5.place_market_buy(
                symbol,
                volume,
                stop_loss=stop_loss,
                take_profit=take_profit,
                client_order_id=client_order_id,
            )
            return {**result, "execution_mode": "direct", "is_queued": False}
        return self._queue_job(
            db,
            owner_id=owner_id,
            signal_symbol=signal_symbol,
            execution_symbol=symbol,
            action="BUY",
            volume=volume,
            stop_loss=stop_loss,
            take_profit=take_profit,
            client_order_id=client_order_id,
            execution_request_id=execution_request_id,
        )

    async def place_market_sell(
        self,
        db: Session,
        symbol: str,
        volume: Decimal,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        client_order_id: str | None = None,
        owner_id: str | None = None,
        signal_symbol: str | None = None,
        execution_request_id: int | None = None,
    ) -> dict[str, Any]:
        if self.execution_mode == "direct":
            # SELL in this app closes a long position (an exit), so the user
            # live entry gate must not block it.
            result = await self.mt5.place_market_sell(
                symbol,
                volume,
                stop_loss=stop_loss,
                take_profit=take_profit,
                client_order_id=client_order_id,
            )
            return {**result, "execution_mode": "direct", "is_queued": False}
        return self._queue_job(
            db,
            owner_id=owner_id,
            signal_symbol=signal_symbol,
            execution_symbol=symbol,
            action="SELL",
            volume=volume,
            stop_loss=stop_loss,
            take_profit=take_profit,
            client_order_id=client_order_id,
            execution_request_id=execution_request_id,
        )

    async def close_position(
        self,
        db: Session,
        symbol: str,
        volume: Decimal,
        position_ticket: int,
        client_order_id: str | None = None,
        owner_id: str | None = None,
        signal_symbol: str | None = None,
        execution_request_id: int | None = None,
        management_state_id: int | None = None,
        management_expected_version: int | None = None,
        management_action: str | None = None,
        post_close_stop_loss: float | None = None,
    ) -> dict[str, Any]:
        if int(position_ticket) <= 0:
            raise ValueError("A valid MT5 position ticket is required for CLOSE_LONG execution.")
        if self.execution_mode == "direct":
            result = await self.mt5.close_position(
                symbol,
                volume,
                position_ticket=int(position_ticket),
                client_order_id=client_order_id,
            )
            return {**result, "execution_mode": "direct", "is_queued": False}
        return self._queue_job(
            db,
            owner_id=owner_id,
            signal_symbol=signal_symbol,
            execution_symbol=symbol,
            action="CLOSE_LONG",
            volume=volume,
            stop_loss=post_close_stop_loss,
            take_profit=None,
            client_order_id=client_order_id,
            execution_request_id=execution_request_id,
            position_ticket=int(position_ticket),
            management_state_id=management_state_id,
            management_expected_version=management_expected_version,
            management_action=management_action,
        )

    async def amend_position_protection(
        self,
        db: Session,
        symbol: str,
        position_ticket: int,
        stop_loss: float,
        take_profit: float | None = None,
        client_order_id: str | None = None,
        owner_id: str | None = None,
        management_state_id: int | None = None,
        management_expected_version: int | None = None,
        management_action: str | None = None,
    ) -> dict[str, Any]:
        if self.execution_mode == "direct":
            result = await self.mt5.modify_position_protection(
                symbol,
                position_ticket=position_ticket,
                stop_loss=stop_loss,
                take_profit=take_profit,
            )
            return {**result, "execution_mode": "direct", "is_queued": False}
        return self._queue_job(
            db,
            owner_id=owner_id,
            signal_symbol=symbol,
            execution_symbol=symbol,
            action="AMEND_PROTECTION",
            volume=Decimal("0"),
            stop_loss=stop_loss,
            take_profit=take_profit,
            client_order_id=client_order_id,
            execution_request_id=None,
            position_ticket=position_ticket,
            management_state_id=management_state_id,
            management_expected_version=management_expected_version,
            management_action=management_action,
        )

    def _queue_job(
        self,
        db: Session,
        owner_id: str | None,
        signal_symbol: str | None,
        execution_symbol: str,
        action: str,
        volume: Decimal,
        stop_loss: float | None,
        take_profit: float | None,
        client_order_id: str | None,
        execution_request_id: int | None,
        position_ticket: int | None = None,
        management_state_id: int | None = None,
        management_expected_version: int | None = None,
        management_action: str | None = None,
    ) -> dict[str, Any]:
        tenant_id = (owner_id or "").strip()
        if not tenant_id:
            raise ValueError("Tenant scope is required for queued MT5 execution.")
        set_database_tenant(db, tenant_id)
        active_profile = db.scalar(select(Mt5Profile).where(Mt5Profile.tenant_id == tenant_id, Mt5Profile.is_active.is_(True)).limit(1))
        if active_profile is None:
            raise ValueError("An active tenant MT5 profile is required before queueing execution.")
        if action == "BUY":
            # Resolve the profile's real user live config before the job row is
            # created, so a base/stale settings object cannot skip the gate.
            gate_config_id, gate_track = self._resolve_order_gate_config(
                db,
                tenant_id,
                active_profile,
                execution_request_id=execution_request_id,
                config_id=getattr(self.settings, "strategy_config_id", None),
                config_track=getattr(self.settings, "strategy_config_track", "") or "",
            )
            gate_reason = enforce_user_live_order_gate(
                db,
                TenantScope(tenant_id=tenant_id),
                active_profile,
                gate_config_id,
                config_track=gate_track,
            )
            if gate_reason:
                raise PermissionError(gate_reason)
        normalized_client_order_id = (client_order_id or "").strip()
        if normalized_client_order_id:
            existing = db.scalar(
                select(Mt5ExecutionJob).where(
                    Mt5ExecutionJob.tenant_id == tenant_id,
                    Mt5ExecutionJob.client_order_id == normalized_client_order_id,
                    Mt5ExecutionJob.status.in_(["QUEUED", "CLAIMED", "FILLED"]),
                ).order_by(Mt5ExecutionJob.id.desc()).limit(1)
            )
            if existing is not None:
                return {
                    "job_id": existing.id,
                    "order": self.queue_order_reference(existing.id),
                    "volume": float(existing.volume),
                    "status": existing.status,
                    "execution_mode": "queue",
                    "is_queued": existing.status != "FILLED",
                    "is_duplicate": True,
                }
        job = Mt5ExecutionJob(
            tenant_id=tenant_id,
            owner_id=tenant_id,
            profile_id=active_profile.id,
            execution_request_id=execution_request_id,
            client_order_id=normalized_client_order_id or f"queued-{action.lower()}-{datetime.now(UTC).timestamp()}",
            signal_symbol=(signal_symbol or "").strip() or None,
            execution_symbol=execution_symbol,
            action=action,
            volume=float(volume),
            stop_loss=stop_loss,
            take_profit=take_profit,
            position_ticket=position_ticket,
            management_state_id=management_state_id,
            management_expected_version=management_expected_version,
            management_action=management_action,
            status="QUEUED",
        )
        db.add(job)
        db.flush()
        job_id = job.id
        volume = float(job.volume)
        db.commit()
        return {
            "job_id": job_id,
            "order": self.queue_order_reference(job_id),
            "volume": volume,
            "status": "QUEUED",
            "execution_mode": "queue",
            "is_queued": True,
        }

    def queue_order_reference(self, job_id: int) -> str:
        return f"queue-job-{job_id}"

    def claim_next_job(
        self,
        db: Session,
        scope: TenantScope,
        profile_id: int,
        *,
        worker_id: str,
        fencing_token: int,
    ) -> Mt5ExecutionJob | None:
        self.release_stale_claims(db, scope)

        # One short transaction for the lease check and row claim. Returning a
        # SQLAlchemy object is safe because workers use WorkerSessionLocal with
        # expire_on_commit=False; no post-commit refresh is allowed here.
        with tenant_transaction(db, scope.tenant_id):
            # Verify worker holds valid lease with matching fencing token
            lease = db.scalar(
                select(Mt5WorkerLease).where(
                    Mt5WorkerLease.tenant_id == scope.tenant_id,
                    Mt5WorkerLease.profile_id == profile_id,
                )
            )
            if lease is None or lease.worker_id != worker_id or lease.fencing_token != fencing_token:
                return None

            # Use FOR UPDATE SKIP LOCKED on PostgreSQL for concurrent safety
            statement = (
                select(Mt5ExecutionJob)
                .where(
                    Mt5ExecutionJob.status == "QUEUED",
                    Mt5ExecutionJob.tenant_id == scope.tenant_id,
                    Mt5ExecutionJob.profile_id == profile_id,
                )
                .order_by(Mt5ExecutionJob.submitted_at.asc(), Mt5ExecutionJob.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            job = db.scalar(statement)
            if job is None:
                return None

            job.status = "CLAIMED"
            job.claimed_at = datetime.now(UTC)
            job.claimed_by_worker_id = worker_id
            job.lease_fencing_token = fencing_token
            db.add(job)
            db.flush()
        return job

    def release_stale_claims(self, db: Session, scope: TenantScope) -> int:
        timeout = max(60, int(self.settings.mt5_worker_claim_timeout_seconds))
        now = datetime.now(UTC)
        cutoff = now - timedelta(seconds=timeout)
        with tenant_transaction(db, scope.tenant_id):
            rows = db.scalars(
                select(Mt5ExecutionJob).where(
                    Mt5ExecutionJob.status == "CLAIMED",
                    Mt5ExecutionJob.tenant_id == scope.tenant_id,
                    Mt5ExecutionJob.claimed_at.is_not(None),
                )
            ).all()
            stale = []
            for row in rows:
                claimed_at = row.claimed_at
                if claimed_at is not None and claimed_at.tzinfo is None:
                    claimed_at = claimed_at.replace(tzinfo=UTC)
                if claimed_at is None or claimed_at >= cutoff:
                    continue

                # Only requeue after the owning lease is gone, superseded, or
                # expired. A long broker call with a live lease must keep its job.
                lease = db.scalar(
                    select(Mt5WorkerLease).where(
                        Mt5WorkerLease.tenant_id == scope.tenant_id,
                        Mt5WorkerLease.profile_id == row.profile_id,
                    )
                )
                lease_is_stale = lease is None
                if lease is not None:
                    expires_at = lease.expires_at
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=UTC)
                    lease_is_stale = (
                        lease.worker_id != row.claimed_by_worker_id
                        or lease.fencing_token != row.lease_fencing_token
                        or expires_at <= now
                    )
                if lease_is_stale:
                    stale.append(row)

            for row in stale:
                row.status = "QUEUED"
                row.claimed_at = None
                row.claimed_by_worker_id = None
                row.lease_fencing_token = None
                db.add(row)
            return len(stale)

    async def process_next_job(
        self,
        db: Session,
        runtime_settings: Settings,
        profile_service: Mt5ProfileService | None = None,
        scope: TenantScope | None = None,
        profile_id: int | None = None,
        worker_id: str | None = None,
        fencing_token: int | None = None,
    ) -> dict[str, Any] | None:
        if scope is None or profile_id is None or worker_id is None or fencing_token is None:
            raise ValueError("Tenant scope, profile ID, worker ID, and fencing token are required for worker execution.")
        job = self.claim_next_job(db, scope, profile_id, worker_id=worker_id, fencing_token=fencing_token)
        if job is None:
            return None

        # Per-job safety checks (fail closed). The worker re-checks these on
        # every job because a profile, terminal path, or lease can change after
        # the worker started.
        _now = datetime.now(UTC)
        _lease = db.scalar(
            select(Mt5WorkerLease).where(
                Mt5WorkerLease.tenant_id == scope.tenant_id,
                Mt5WorkerLease.profile_id == profile_id,
            )
        )
        _lease_ok = (
            _lease is not None
            and _lease.worker_id == worker_id
            and _lease.fencing_token == fencing_token
            and (  # expiry check
                (_lease.expires_at if _lease.expires_at.tzinfo is not None else _lease.expires_at.replace(tzinfo=UTC))
                > _now
            )
        )
        if not _lease_ok:
            error = "Queued MT5 execution blocked: worker lease is invalid or expired."
            self.fail_job(db, job, error)
            return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}

        _worker_profile = None
        if profile_service is not None:
            try:
                _worker_profile = profile_service.get_profile(db, profile_id, scope)
            except Exception as exc:
                error = f"Queued MT5 execution blocked: {exc}"
                self.fail_job(db, job, error)
                return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}

        # Terminal path must belong to the profile and stay under the root.
        if _worker_profile is not None:
            _root = (getattr(runtime_settings, "mt5_terminal_root", "") or "").strip()
            try:
                _resolved = profile_service._resolve_terminal_path(
                    getattr(_worker_profile, "terminal_path", None),
                    tenant_id=getattr(_worker_profile, "tenant_id", None),
                    profile_id=getattr(_worker_profile, "id", None),
                )
            except Exception as exc:
                error = f"Queued MT5 execution blocked: {exc}"
                self.fail_job(db, job, error)
                return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}
            if _root:
                try:
                    _under = Path(_resolved).resolve().is_relative_to(Path(_root).resolve())
                except (ValueError, OSError):
                    _under = str(Path(_resolved)).startswith(str(Path(_root)))
                if not _under:
                    error = "Queued MT5 execution blocked: terminal path is outside MT5_TERMINAL_ROOT."
                    self.fail_job(db, job, error)
                    return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}

        emergency_reason = self.emergency_stop.entry_block_reason(db, job.action, scope)
        if emergency_reason:
            error = f"Queued MT5 execution blocked before broker submission: {emergency_reason}"
            self.fail_job(db, job, error)
            return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}

        # Only BUY opens a new position here. SELL is a position-closing exit
        # and must not be blocked by the plan or user live entry gate.
        if job.action == "BUY":
            try:
                require_live_execution(db, scope.tenant_id)
                require_entitlement(db, scope, capability="live_execution")
            except PermissionError as exc:
                self.fail_job(db, job, str(exc))
                return {"status": "FAILED", "error": str(exc), "client_order_id": job.client_order_id}

        # Demo-account gate on the stored proven facts (item 18). A free
        # (PAPER) plan tenant may send orders only from a proven demo
        # account. This check needs no broker call, so it runs before
        # the order path; the fresh terminal check below runs again
        # right before the order sends.
        worker_profile = None
        if profile_service is not None and hasattr(profile_service, "get_profile"):
            worker_profile = profile_service.get_profile(db, profile_id, scope)
            try:
                require_verified_demo_account(
                    db,
                    scope.tenant_id,
                    worker_profile,
                    {
                        "trade_mode": worker_profile.verified_trade_mode,
                        "login": worker_profile.verified_login,
                        "server": worker_profile.verified_server,
                    },
                )
            except PermissionError as exc:
                self.fail_job(db, job, str(exc))
                return {"status": "FAILED", "error": str(exc), "client_order_id": job.client_order_id}

        if profile_service is not None:
            active_profile = profile_service.get_active_profile(db, scope)
            if active_profile is not None:
                if active_profile.id != profile_id:
                    error = "Queued MT5 execution blocked: worker profile lease is no longer active."
                    self.fail_job(db, job, error)
                    return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}
                runtime_settings = profile_service.build_worker_settings(db, profile_id, scope)

        # Resolve the job's user live config after the worker loads runtime
        # settings. The single entry re-check runs below with the fresh
        # account facts from the terminal.
        job_config_id = self._job_strategy_config_id(db, job)
        gate_track = ""
        if job_config_id is None and worker_profile is not None:
            bound = get_profile_user_live_config(
                db, scope.tenant_id, worker_profile.id, active_only=True
            ) or get_profile_user_live_config(db, scope.tenant_id, worker_profile.id)
            if bound is not None:
                job_config_id = bound.id
                gate_track = bound.track
        if job_config_id is None:
            gate_track = str(getattr(runtime_settings, "strategy_config_track", "") or "")
            if gate_track == "user_live":
                job_config_id = getattr(runtime_settings, "strategy_config_id", None)

        client = self.mt5_client_factory(runtime_settings)
        max_attempts = max(1, int(getattr(runtime_settings, "mt5_operation_max_retries", 0) or 0) + 1)
        backoff_seconds = max(0.0, float(getattr(runtime_settings, "mt5_operation_retry_backoff_seconds", 0.0) or 0.0))

        # Fresh terminal check: prove the account kind again right before
        # the order sends, so a changed login, server, or account kind
        # stops the job even if the stored facts still look clean.
        fresh_account: dict[str, Any] | None = None
        if worker_profile is not None:
            try:
                fresh_account = await client.get_account_info()
            except Exception as exc:
                error = f"MT5 account check failed before order: {exc}"
                self.fail_job(db, job, error)
                return {"status": "FAILED", "error": error, "client_order_id": job.client_order_id}
            try:
                require_verified_demo_account(db, scope.tenant_id, worker_profile, fresh_account)
            except PermissionError as exc:
                self.fail_job(db, job, str(exc))
                return {"status": "FAILED", "error": str(exc), "client_order_id": job.client_order_id}

        # Single user live entry re-check, after runtime settings and the
        # fresh account facts are loaded. BUY only; exits are never blocked.
        if job.action == "BUY":
            gate_reason = enforce_user_live_order_gate(
                db,
                scope,
                worker_profile,
                job_config_id,
                config_track=gate_track,
                fresh_account=fresh_account,
            )
            if gate_reason:
                self.cancel_job(db, job, gate_reason)
                return {
                    "status": "CANCELLED",
                    "error": gate_reason,
                    "client_order_id": job.client_order_id,
                }

        if worker_profile is not None and fresh_account is not None:
            # Refresh the stored facts from this proven login.
            try:
                worker_profile.verified_trade_mode = int(fresh_account["trade_mode"])
            except (KeyError, TypeError, ValueError):
                pass
            try:
                worker_profile.verified_login = int(fresh_account["login"])
            except (KeyError, TypeError, ValueError):
                pass
            if fresh_account.get("server"):
                worker_profile.verified_server = str(fresh_account["server"]).strip()[:100]
            db.add(worker_profile)
            db.commit()

        for attempt in range(1, max_attempts + 1):
            self._heartbeat_claim(db, job)
            try:
                volume = Decimal(str(job.volume))
                if job.action == "BUY":
                    result = await client.place_market_buy(
                        job.execution_symbol,
                        volume,
                        stop_loss=job.stop_loss,
                        take_profit=job.take_profit,
                        client_order_id=job.client_order_id,
                    )
                elif job.action == "AMEND_PROTECTION":
                    if job.position_ticket is None or job.stop_loss is None:
                        raise RuntimeError("Queued protection amendment is missing its position ticket or stop loss.")
                    result = await client.modify_position_protection(
                        job.execution_symbol,
                        position_ticket=int(job.position_ticket),
                        stop_loss=float(job.stop_loss),
                        take_profit=job.take_profit,
                    )
                elif job.action == "CLOSE_LONG":
                    if job.position_ticket is None:
                        raise RuntimeError("Queued CLOSE_LONG job is missing its MT5 position ticket.")
                    result = await client.close_position(
                        job.execution_symbol,
                        volume,
                        position_ticket=int(job.position_ticket),
                        client_order_id=job.client_order_id,
                    )
                    if job.management_action == "PARTIAL_AND_AMEND" and job.stop_loss is not None:
                        protection = await client.modify_position_protection(
                            job.execution_symbol,
                            position_ticket=int(job.position_ticket),
                            stop_loss=float(job.stop_loss),
                            take_profit=job.take_profit,
                        )
                        result = {**result, "protection": protection}
                else:
                    result = await client.place_market_sell(
                        job.execution_symbol,
                        volume,
                        stop_loss=job.stop_loss,
                        take_profit=job.take_profit,
                        client_order_id=job.client_order_id,
                    )
                try:
                    result = {**result, "_tca_market_state": await client.get_symbol_market_state(job.execution_symbol)}
                except Exception:
                    pass
                self.complete_job(db, job, result)
                return result
            except Exception as exc:
                if isinstance(exc, PermissionError):
                    # The lease was superseded; do not write a stale result.
                    raise
                transient = self._is_transient_execution_error(exc)
                if transient and attempt < max_attempts:
                    if backoff_seconds > 0:
                        await asyncio.sleep(backoff_seconds * attempt)
                    continue
                self.fail_job(db, job, str(exc))
                raise

        return None

    def _assert_active_claim(self, db: Session, job: Mt5ExecutionJob) -> None:
        """Reject writes from a worker whose claim or lease was superseded."""
        if job.status != "CLAIMED":
            raise PermissionError("Job is no longer claimed; refusing to update a stale result.")
        if not job.claimed_by_worker_id or job.lease_fencing_token is None:
            return
        lease = db.scalar(
            select(Mt5WorkerLease).where(
                Mt5WorkerLease.tenant_id == job.tenant_id,
                Mt5WorkerLease.profile_id == job.profile_id,
            )
        )
        if (
            lease is None
            or lease.worker_id != job.claimed_by_worker_id
            or lease.fencing_token != job.lease_fencing_token
        ):
            raise PermissionError("Worker lease was lost; refusing to update a stale claim.")

    def _heartbeat_claim(self, db: Session, job: Mt5ExecutionJob) -> None:
        with tenant_transaction(db, job.tenant_id):
            self._assert_active_claim(db, job)
            job.claimed_at = datetime.now(UTC)
            db.add(job)
            db.flush()

    def _is_transient_execution_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        markers = (
            "timed out",
            "timeout",
            "no connection",
            "network",
            "initialize failed",
            "trade context busy",
            "temporar",
            "connection",
        )
        return any(marker in text for marker in markers)

    def _resolve_order_gate_config(
        self,
        db: Session,
        tenant_id: str,
        profile: Mt5Profile | None,
        *,
        execution_request_id: int | None = None,
        config_id: int | None = None,
        config_track: str = "",
    ) -> tuple[int | None, str]:
        """Return the user live config that must gate an entry order.

        The active config bound to the profile wins, then a bound inactive
        config (fail closed), then the execution request tag, then settings.
        """
        if profile is not None:
            bound = get_profile_user_live_config(
                db, tenant_id, profile.id, active_only=True
            ) or get_profile_user_live_config(db, tenant_id, profile.id)
            if bound is not None:
                return int(bound.id), bound.track
        if execution_request_id is not None:
            request = db.scalar(
                select(ExecutionRequest).where(
                    ExecutionRequest.id == int(execution_request_id),
                    ExecutionRequest.tenant_id == tenant_id,
                )
            )
            if request is not None and request.strategy_config_id is not None:
                return int(request.strategy_config_id), ""
        if config_id is not None:
            return int(config_id), str(config_track or "")
        return None, str(config_track or "")

    async def _enforce_direct_user_live_gate(self, db: Session, owner_id: str | None) -> None:
        """Gate a direct-mode MT5 entry with fresh terminal account facts."""
        tenant_id = (owner_id or "").strip()
        if not tenant_id:
            return
        scope = TenantScope(tenant_id=tenant_id)
        set_database_tenant(db, tenant_id)
        profile = db.scalar(
            select(Mt5Profile).where(
                Mt5Profile.tenant_id == tenant_id,
                Mt5Profile.is_active.is_(True),
            ).limit(1)
        )
        config_id, track = self._resolve_order_gate_config(
            db,
            tenant_id,
            profile,
            config_id=getattr(self.settings, "strategy_config_id", None),
            config_track=str(getattr(self.settings, "strategy_config_track", "") or ""),
        )
        config = None
        if config_id is not None:
            config = db.scalar(
                select(StrategyConfig).where(
                    StrategyConfig.id == int(config_id),
                    StrategyConfig.tenant_id == tenant_id,
                )
            )
        is_user_live = track.strip().lower() == StrategyConfig.TRACK_USER_LIVE or (
            config is not None and config.track == StrategyConfig.TRACK_USER_LIVE
        )
        if not is_user_live:
            return
        try:
            fresh_account = await self.mt5.get_account_info()
        except Exception as exc:
            raise PermissionError(f"MT5 account check failed before order: {exc}") from exc
        reason = enforce_user_live_order_gate(
            db,
            scope,
            profile,
            config_id,
            config_track=track,
            fresh_account=fresh_account,
        )
        if reason:
            raise PermissionError(reason)

    def _job_strategy_config_id(self, db: Session, job: Mt5ExecutionJob) -> int | None:
        """Return the strategy config id stamped on a queued job."""
        if job.execution_request_id is not None:
            request = db.scalar(
                select(ExecutionRequest).where(
                    ExecutionRequest.id == job.execution_request_id,
                    ExecutionRequest.tenant_id == job.tenant_id,
                )
            )
            if request is not None and request.strategy_config_id is not None:
                return int(request.strategy_config_id)
        trade = db.scalar(
            select(Trade).where(
                Trade.tenant_id == job.tenant_id,
                Trade.exchange_order_id == self.queue_order_reference(job.id),
            ).limit(1)
        )
        if trade is not None and trade.strategy_config_id is not None:
            return int(trade.strategy_config_id)
        return None

    def cancel_job(self, db: Session, job: Mt5ExecutionJob, error: str) -> None:
        """Cancel a claimed queued job refused by the user live order gate."""
        with tenant_transaction(db, job.tenant_id):
            self._assert_active_claim(db, job)
            job.status = "CANCELLED"
            job.error = error[:255]
            job.completed_at = datetime.now(UTC)
            db.add(job)
            self._sync_execution_records(db, job, result=None, failed=True)
            db.flush()

    def complete_job(self, db: Session, job: Mt5ExecutionJob, result: dict[str, Any]) -> None:
        with tenant_transaction(db, job.tenant_id):
            self._assert_active_claim(db, job)
            queued_trade = db.scalar(
                select(Trade).where(Trade.tenant_id == job.tenant_id, Trade.exchange_order_id == self.queue_order_reference(job.id)).limit(1)
            )
            job.status = "FILLED"
            job.result_payload = json.dumps(result, default=str)
            job.error = None
            job.completed_at = datetime.now(UTC)
            db.add(job)
            self._sync_execution_records(db, job, result=result, failed=False)
            if queued_trade is not None and not queued_trade.is_dry_run:
                state = result.get("_tca_market_state") or {}
                bid, ask = float(state.get("bid") or 0.0), float(state.get("ask") or 0.0)
                mid = (bid + ask) / 2.0 if bid > 0 and ask > 0 else 0.0
                ExecutionCostService.record(
                    db,
                    scope=TenantScope(tenant_id=job.tenant_id),
                    provider="mt5",
                    execution_symbol=str(queued_trade.execution_symbol or queued_trade.symbol),
                    spread_bps=((ask - bid) / mid * 10000.0) if mid > 0 else 0.0,
                    slippage_bps=max(0.0, float(queued_trade.slippage_pct or 0.0) * 100.0),
                    fee_bps=(float(queued_trade.fee_amount or 0.0) / float(queued_trade.quote_amount or 1.0) * 10000.0),
                    source="QUEUED_EXECUTION_TCA",
                )
            db.flush()

    def fail_job(self, db: Session, job: Mt5ExecutionJob, error: str) -> None:
        with tenant_transaction(db, job.tenant_id):
            self._assert_active_claim(db, job)
            job.status = "FAILED"
            job.error = error[:255]
            job.completed_at = datetime.now(UTC)
            db.add(job)
            self._sync_execution_records(db, job, result=None, failed=True)
            db.flush()

    def _sync_execution_records(self, db: Session, job: Mt5ExecutionJob, result: dict[str, Any] | None, failed: bool) -> None:
        if job.execution_request_id is not None:
            request = db.scalar(select(ExecutionRequest).where(ExecutionRequest.id == job.execution_request_id, ExecutionRequest.tenant_id == job.tenant_id))
            if request is not None:
                request.status = "FAILED" if failed else "FILLED"
                request.error = job.error
                request.broker_order_id = None if failed else str((result or {}).get("order") or (result or {}).get("deal") or job.id)
                request.completed_at = datetime.now(UTC)
                db.add(request)

        if job.management_state_id is not None and job.management_action and not failed:
            management_action = ManagementAction(
                action=job.management_action,
                state_id=int(job.management_state_id),
                expected_version=int(job.management_expected_version or 0),
                new_stop=job.stop_loss,
                exit_quantity=float(job.volume),
                reason="Confirmed queued broker management action.",
            )
            state = self.position_management.apply(
                db,
                management_action,
                float((result or {}).get("price") or 0.0),
                tenant_id=job.tenant_id,
            )
            if management_action.action == "EXIT_ALL":
                self.position_management.close_symbol(db, state.execution_symbol, job.tenant_id)

        trade = db.scalar(select(Trade).where(Trade.tenant_id == job.tenant_id, Trade.exchange_order_id == self.queue_order_reference(job.id)).limit(1))
        if trade is None:
            return
        if failed:
            trade.status = "FAILED"
            trade.reconciliation_status = "FAILED"
            trade.notes = f"{trade.notes or ''} | queue_failed={job.error}".strip(" |")
            db.add(trade)
            _journal = db.scalar(select(SignalJournal).where(SignalJournal.trade_id == trade.id))
            if _journal is not None:
                _journal.outcome = "FAILED"
                db.add(_journal)
            return

        fill_price = float((result or {}).get("price") or trade.intended_price or trade.price)
        executed_quantity = float((result or {}).get("volume") or trade.quantity)
        trade.status = "FILLED"
        trade.price = fill_price
        trade.fill_price = fill_price
        intended_price = float(trade.intended_price or trade.price or fill_price)
        trade.slippage_pct = abs(fill_price - intended_price) / intended_price * 100.0 if intended_price > 0 else 0.0
        trade.quantity = executed_quantity
        trade.quote_amount = fill_price * executed_quantity
        trade.fee_amount = float((result or {}).get("commission") or (trade.quote_amount * float(self.settings.fee_rate)))
        trade.exchange_order_id = str((result or {}).get("order") or (result or {}).get("deal") or self.queue_order_reference(job.id))
        trade.broker_position_id = trade.exchange_order_id
        trade.reconciliation_status = "PENDING"
        db.add(trade)
        _journal = db.scalar(select(SignalJournal).where(SignalJournal.trade_id == trade.id))
        if _journal is not None:
            _journal.outcome = trade.outcome
            db.add(_journal)
        if trade.side == "BUY":
            self.position_management.activate(db, trade.id, tenant_id=job.tenant_id)
        elif trade.side == "SELL":
            trade.realized_pnl, trade.realized_pnl_pct = TradeAccountingService.realized_pnl_for_sell(
                db,
                signal_symbol=str(trade.signal_symbol or trade.symbol),
                execution_symbol=str(trade.execution_symbol or trade.symbol),
                sell_quantity=executed_quantity,
                sell_quote_amount=trade.quote_amount,
                sell_fee_amount=float(trade.fee_amount or 0.0),
                exclude_trade_id=trade.id,
                tenant_id=job.tenant_id,
            )
            trade.outcome = (
                "OPEN"
                if trade.realized_pnl is None
                else "PROFIT"
                if trade.realized_pnl > 0
                else "LOSS"
                if trade.realized_pnl < 0
                else "BREAKEVEN"
            )
            self.strategy_attribution.close_open(db, exit_trade=trade)
            self.position_management.close_symbol(db, str(trade.execution_symbol or trade.symbol), job.tenant_id)
            _sell_journal = db.scalar(select(SignalJournal).where(SignalJournal.trade_id == trade.id))
            if _sell_journal is not None:
                _sell_journal.outcome = trade.outcome
                db.add(_sell_journal)
            from app.models import PositionManagementState
            _states = db.scalars(
                select(PositionManagementState).where(
                    PositionManagementState.execution_symbol == str(trade.execution_symbol or trade.symbol),
                    PositionManagementState.tenant_id == job.tenant_id,
                )
            ).all()
            for _state in _states:
                _entry_journal = db.scalar(select(SignalJournal).where(SignalJournal.trade_id == _state.entry_trade_id))
                if _entry_journal is not None:
                    _entry_journal.outcome = trade.outcome
                    db.add(_entry_journal)
