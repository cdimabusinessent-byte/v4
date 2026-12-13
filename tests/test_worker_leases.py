from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Mt5ExecutionJob,
    Mt5Profile,
    Mt5WorkerLease,
    Tenant,
    TenantEntitlement,
)
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenancy import TenantScope, set_database_tenant


def _create_tenant(db: Session, name: str) -> Tenant:
    tenant = Tenant(id=str(uuid4()), name=name)
    db.add(tenant)
    db.commit()
    return tenant


def _setup_worker(
    db: Session,
    *,
    name: str = "Test Tenant",
    login: int = 12345,
    max_active_workers: int = 2,
) -> tuple[Tenant, Mt5Profile, TenantEntitlement]:
    tenant = _create_tenant(db, name)
    set_database_tenant(db, tenant.id)
    profile = Mt5Profile(
        tenant_id=tenant.id,
        label=f"{name} Profile",
        login=login,
        password_encrypted="encrypted",
        server="Test-Server",
        symbols_csv="EURUSD",
        volume_lots=0.1,
        is_active=True,
    )
    entitlement = TenantEntitlement(
        tenant_id=tenant.id,
        max_active_workers=max_active_workers,
        live_execution_allowed=True,
    )
    db.add_all([profile, entitlement])
    db.commit()
    return tenant, profile, entitlement


@pytest.mark.postgres
def test_worker_lease_acquire_and_heartbeat(postgres_db):
    """A worker can acquire and heartbeat its tenant/profile lease."""
    tenant, profile, _ = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    service = Mt5WorkerLeaseService(lease_seconds=60)

    lease = service.acquire(postgres_db, scope, profile.id, "worker-1")
    assert lease.worker_id == "worker-1"
    assert lease.fencing_token == 1
    assert lease.profile_id == profile.id

    lease = service.heartbeat(postgres_db, scope, profile.id, "worker-1", 1)
    assert lease.fencing_token == 1
    assert lease.worker_id == "worker-1"


@pytest.mark.postgres
def test_worker_lease_fencing_blocks_stale_worker(postgres_db):
    """An expired lease bumps the fencing token and rejects the old worker."""
    tenant, profile, _ = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    service = Mt5WorkerLeaseService(lease_seconds=60)

    service.acquire(postgres_db, scope, profile.id, "worker-1")

    with pytest.raises(PermissionError, match="already held"):
        service.acquire(postgres_db, scope, profile.id, "worker-2")

    # Simulate expiry, then let worker 2 take over.
    set_database_tenant(postgres_db, tenant.id)
    row = postgres_db.scalar(
        select(Mt5WorkerLease).where(Mt5WorkerLease.profile_id == profile.id)
    )
    assert row is not None
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    postgres_db.add(row)
    postgres_db.commit()

    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"
    assert lease.fencing_token == 2

    with pytest.raises(PermissionError, match="fenced"):
        service.heartbeat(postgres_db, scope, profile.id, "worker-1", 1)

    lease = service.heartbeat(postgres_db, scope, profile.id, "worker-2", 2)
    assert lease.fencing_token == 2


@pytest.mark.postgres
def test_worker_lease_release(postgres_db):
    """Release deletes the lease and a new worker can acquire it."""
    tenant, profile, _ = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    service = Mt5WorkerLeaseService(lease_seconds=60)

    service.acquire(postgres_db, scope, profile.id, "worker-1")
    assert service.release(postgres_db, scope, profile.id, "worker-1", 1) is True

    set_database_tenant(postgres_db, tenant.id)
    assert (
        postgres_db.scalar(
            select(Mt5WorkerLease).where(Mt5WorkerLease.profile_id == profile.id)
        )
        is None
    )

    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"
    assert lease.fencing_token == 1


@pytest.mark.postgres
def test_worker_lease_entitlement_quota(postgres_db):
    """A zero-worker entitlement blocks acquisition."""
    tenant, profile, _ = _setup_worker(postgres_db, max_active_workers=0)
    scope = TenantScope(tenant_id=tenant.id)
    service = Mt5WorkerLeaseService(lease_seconds=60)

    with pytest.raises(PermissionError, match="quota reached"):
        service.acquire(postgres_db, scope, profile.id, "worker-1")


@pytest.mark.postgres
def test_worker_lease_cross_tenant_isolation(postgres_db):
    """Two tenants can hold independent leases for their own profiles."""
    tenant_a, profile_a, _ = _setup_worker(postgres_db, name="Tenant A", login=12345)
    tenant_b, profile_b, _ = _setup_worker(postgres_db, name="Tenant B", login=67890)
    service = Mt5WorkerLeaseService(lease_seconds=60)

    service.acquire(postgres_db, TenantScope(tenant_a.id), profile_a.id, "worker-1")
    service.acquire(postgres_db, TenantScope(tenant_b.id), profile_b.id, "worker-1")

    set_database_tenant(postgres_db, tenant_a.id)
    leases_a = postgres_db.scalars(select(Mt5WorkerLease)).all()
    assert [lease.tenant_id for lease in leases_a] == [tenant_a.id]

    set_database_tenant(postgres_db, tenant_b.id)
    leases_b = postgres_db.scalars(select(Mt5WorkerLease)).all()
    assert [lease.tenant_id for lease in leases_b] == [tenant_b.id]


@pytest.mark.postgres
def test_claim_and_release_stale_claim_under_rls(postgres_db):
    """Claiming, persisting, and requeueing work without losing the tenant GUC."""
    tenant, profile, _ = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    lease_service = Mt5WorkerLeaseService(lease_seconds=60)
    lease = lease_service.acquire(postgres_db, scope, profile.id, "worker-1")

    settings = Settings(
        database_url="sqlite:///:memory:",
        execution_provider="mt5",
        mt5_execution_mode="queue",
        mt5_runtime_owner_id=tenant.id,
        mt5_worker_claim_timeout_seconds=120,
    )
    execution = Mt5ExecutionService(settings, mt5_client=object())
    queued = execution._queue_job(
        postgres_db,
        owner_id=tenant.id,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="BUY",
        volume=0.01,
        stop_loss=None,
        take_profit=None,
        client_order_id="claim-test-1",
        execution_request_id=None,
    )

    job = execution.claim_next_job(
        postgres_db,
        scope,
        profile.id,
        worker_id="worker-1",
        fencing_token=lease.fencing_token,
    )
    assert job is not None
    assert job.id == queued["job_id"]
    assert job.status == "CLAIMED"
    assert job.claimed_by_worker_id == "worker-1"
    assert job.lease_fencing_token == lease.fencing_token

    # The claim commit ended the GUC transaction; the session hook must reapply
    # it so this post-commit read still sees the row.
    set_database_tenant(postgres_db, tenant.id)
    persisted = postgres_db.get(Mt5ExecutionJob, queued["job_id"])
    assert persisted is not None
    assert persisted.status == "CLAIMED"

    persisted.claimed_at = datetime.now(UTC) - timedelta(seconds=999)
    postgres_db.add(persisted)
    postgres_db.commit()

    # The lease is still live, so a slow broker call must keep its claim.
    assert execution.release_stale_claims(postgres_db, scope) == 0
    set_database_tenant(postgres_db, tenant.id)
    assert postgres_db.get(Mt5ExecutionJob, queued["job_id"]).status == "CLAIMED"

    # Once the owning lease expires, the claim is safely requeued.
    lease_row = postgres_db.scalar(
        select(Mt5WorkerLease).where(Mt5WorkerLease.profile_id == profile.id)
    )
    assert lease_row is not None
    lease_row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    postgres_db.add(lease_row)
    postgres_db.commit()

    assert execution.release_stale_claims(postgres_db, scope) == 1
    set_database_tenant(postgres_db, tenant.id)
    requeued = postgres_db.get(Mt5ExecutionJob, queued["job_id"])
    assert requeued.status == "QUEUED"
    assert requeued.claimed_by_worker_id is None
    assert requeued.lease_fencing_token is None


@pytest.mark.postgres
async def test_process_next_job_completes_under_rls(postgres_db):
    """The full claim -> broker -> complete path works as beacon_app."""
    tenant, profile, _ = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    lease_service = Mt5WorkerLeaseService(lease_seconds=60)
    lease = lease_service.acquire(postgres_db, scope, profile.id, "worker-1")

    class FakeMt5Client:
        def __init__(self, settings):
            self.settings = settings

        async def place_market_buy(self, symbol, volume, **kwargs):
            return {"order": 1, "price": 1.1, "volume": float(volume)}

        async def get_symbol_market_state(self, symbol):
            return {"bid": 1.1, "ask": 1.1002}

    settings = Settings(
        database_url="sqlite:///:memory:",
        execution_provider="mt5",
        mt5_execution_mode="queue",
        mt5_runtime_owner_id=tenant.id,
        mt5_worker_claim_timeout_seconds=120,
    )
    execution = Mt5ExecutionService(
        settings,
        mt5_client_factory=FakeMt5Client,
        worker_lease_service=lease_service,
    )
    queued = execution._queue_job(
        postgres_db,
        owner_id=tenant.id,
        signal_symbol="EURUSD",
        execution_symbol="EURUSD",
        action="BUY",
        volume=0.01,
        stop_loss=None,
        take_profit=None,
        client_order_id="process-test-1",
        execution_request_id=None,
    )

    result = await execution.process_next_job(
        postgres_db,
        runtime_settings=settings,
        profile_service=None,
        scope=scope,
        profile_id=profile.id,
        worker_id="worker-1",
        fencing_token=lease.fencing_token,
    )
    assert result is not None
    assert result["order"] == 1

    set_database_tenant(postgres_db, tenant.id)
    job = postgres_db.get(Mt5ExecutionJob, queued["job_id"])
    assert job is not None
    assert job.status == "FILLED"
    assert job.completed_at is not None
