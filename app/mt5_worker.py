from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
from uuid import uuid4

from app.config import get_settings
from app.database import WorkerSessionLocal, ensure_database_schema
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5_profiles import Mt5ProfileService, validate_mt5_terminal_path
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenancy import TenantScope
from app.services.tenant_runtime import TenantRuntimeService
from app.services.trading import TradingService

logger = logging.getLogger("beacon.mt5_worker")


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
        # Fail with a readable message before any job runs. A missing terminal
        # is a machine setup problem, not a trading error.
        validate_mt5_terminal_path(worker_settings.mt5_terminal_path)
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
    try:
        while True:
            # Each iteration gets a fresh worker session. Service methods use
            # tenant_transaction(), and the session hook reapplies the GUC after
            # every commit so no operation can run without a tenant scope.
            db = WorkerSessionLocal()
            try:
                lease = lease_service.heartbeat(db, scope, profile_id, worker_id, lease.fencing_token)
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
