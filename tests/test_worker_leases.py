from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.models import Tenant, Mt5Profile, Mt5WorkerLease, TenantEntitlement
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenancy import TenantScope


@pytest.mark.postgres
def test_worker_lease_acquire_and_heartbeat(postgres_db):
    """Test basic worker lease acquisition and heartbeat."""
    # Setup tenant and profile
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    # Set up entitlement
    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)
    postgres_db.add(entitlement)
    postgres_db.commit()

    # Set tenant context
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)

    # Acquire lease
    lease = service.acquire(postgres_db, scope, profile.id, "worker-1")
    assert lease.worker_id == "worker-1"
    assert lease.fencing_token == 1
    assert lease.profile_id == profile.id

    # Heartbeat should work with correct fencing token
    lease = service.heartbeat(postgres_db, scope, profile.id, "worker-1", 1)
    assert lease.fencing_token == 1
    assert lease.worker_id == "worker-1"


@pytest.mark.postgres
def test_worker_lease_fencing_blocks_stale_worker(postgres_db):
    """Test that fencing token prevents stale worker from heartbeating."""
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)
    postgres_db.add(entitlement)
    postgres_db.commit()

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)

    # Worker 1 acquires lease
    service.acquire(postgres_db, scope, profile.id, "worker-1")

    # Worker 2 tries to acquire - should fail because lease is held
    with pytest.raises(PermissionError, match="already held"):
        service.acquire(postgres_db, scope, profile.id, "worker-2")

    # Worker 2 tries to acquire with force (different worker_id) - should bump fencing token
    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"
    assert lease.fencing_token == 2  # Token incremented

    # Worker 1 tries to heartbeat with old token - should fail
    with pytest.raises(PermissionError, match="fenced"):
        service.heartbeat(postgres_db, scope, profile.id, "worker-1", 1)

    # Worker 2 can heartbeat with new token
    lease = service.heartbeat(postgres_db, scope, profile.id, "worker-2", 2)
    assert lease.fencing_token == 2


@pytest.mark.postgres
def test_worker_lease_expiration_allows_new_acquire(postgres_db):
    """Test that expired lease allows new worker to acquire."""
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)
    postgres_db.add(entitlement)
    postgres_db.commit()

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=1)  # Very short lease

    # Acquire lease
    service.acquire(postgres_db, scope, profile.id, "worker-1")

    # Wait for lease to expire
    import time
    time.sleep(1.5)

    # New worker should be able to acquire
    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"
    assert lease.fencing_token == 1


@pytest.mark.postgres
def test_worker_lease_release(postgres_db):
    """Test worker lease release with fencing token."""
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)
    postgres_db.add(entitlement)
    postgres_db.commit()

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)

    # Acquire lease
    service.acquire(postgres_db, scope, profile.id, "worker-1")

    # Release with correct token
    service.release(postgres_db, scope, profile.id, "worker-1", 1)

    # Lease should be deleted
    lease = postgres_db.scalar(
        select(Mt5WorkerLease).where(Mt5WorkerLease.profile_id == profile.id)
    )
    assert lease is None

    # Can acquire again
    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"


@pytest.mark.postgres
def test_worker_lease_entitlement_quota(postgres_db):
    """Test that worker quota is enforced per tenant."""
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    # Quota of 1 worker
    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=1)
    postgres_db.add(entitlement)
    postgres_db.commit()

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)

    # First worker acquires
    service.acquire(postgres_db, scope, profile.id, "worker-1")

    # Second worker should be blocked by quota
    with pytest.raises(PermissionError, match="quota reached"):
        service.acquire(postgres_db, scope, profile.id, "worker-2")

    # Release first worker
    service.release(postgres_db, scope, profile.id, "worker-1", 1)

    # Now second worker can acquire
    lease = service.acquire(postgres_db, scope, profile.id, "worker-2")
    assert lease.worker_id == "worker-2"


@pytest.mark.postgres
async def test_worker_lease_concurrent_acquire(postgres_db):
    """Test concurrent lease acquisition - only one should succeed."""
    tenant = Tenant(name="Test Tenant", slug="test-tenant", owner_id="owner-1")
    postgres_db.add(tenant)
    postgres_db.commit()

    profile = Mt5Profile(
        tenant_id=tenant.id,
        label="Test Profile",
        server="Test-Server",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add(profile)
    postgres_db.commit()

    entitlement = TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)
    postgres_db.add(entitlement)
    postgres_db.commit()

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant.id)})

    scope = TenantScope(tenant_id=str(tenant.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)

    # Simulate concurrent acquisition attempts
    async def try_acquire(worker_id: str):
        try:
            return service.acquire(postgres_db, scope, profile.id, worker_id)
        except PermissionError:
            return None

    # Run concurrent attempts
    results = await asyncio.gather(
        try_acquire("worker-1"),
        try_acquire("worker-2"),
        try_acquire("worker-3"),
    )

    # Only 2 should succeed (quota is 2)
    successful = [r for r in results if r is not None]
    assert len(successful) == 2

    # Third worker should fail
    failed = [r for r in results if r is None]
    assert len(failed) == 1


@pytest.mark.postgres
def test_worker_lease_cross_tenant_isolation(postgres_db):
    """Test that worker leases are isolated per tenant."""
    tenant_a = Tenant(name="Tenant A", slug="tenant-a", owner_id="owner-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b", owner_id="owner-b")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    profile_a = Mt5Profile(
        tenant_id=tenant_a.id,
        label="Profile A",
        server="Server-A",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    profile_b = Mt5Profile(
        tenant_id=tenant_b.id,
        label="Profile B",
        server="Server-B",
        login=67890,
        primary_symbol="USDJPY",
        symbols=["USDJPY"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
        is_active=True,
    )
    postgres_db.add_all([profile_a, profile_b])
    postgres_db.commit()

    entitlement_a = TenantEntitlement(tenant_id=tenant_a.id, max_active_workers=2)
    entitlement_b = TenantEntitlement(tenant_id=tenant_b.id, max_active_workers=2)
    postgres_db.add_all([entitlement_a, entitlement_b])
    postgres_db.commit()

    # Tenant A acquires lease
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_a.id)})
    scope_a = TenantScope(tenant_id=str(tenant_a.id))
    service = Mt5WorkerLeaseService(lease_seconds=60)
    service.acquire(postgres_db, scope_a, profile_a.id, "worker-1")

    # Tenant B should be able to acquire independently
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_b.id)})
    scope_b = TenantScope(tenant_id=str(tenant_b.id))
    service.acquire(postgres_db, scope_b, profile_b.id, "worker-1")

    # Verify isolation
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_a.id)})
    leases_a = postgres_db.scalars(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == tenant_a.id)).all()
    assert len(leases_a) == 1

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_b.id)})
    leases_b = postgres_db.scalars(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == tenant_b.id)).all()
    assert len(leases_b) == 1