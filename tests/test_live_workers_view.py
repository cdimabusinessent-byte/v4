from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (
    Mt5ExecutionJob,
    Mt5Profile,
    Mt5WorkerLease,
    Tenant,
    TenantEntitlement,
)
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenancy import TenantScope, set_database_tenant
from app.services.ui_projections import UiProjectionService


def _setup_worker(db) -> tuple[Tenant, Mt5Profile]:
    tenant = Tenant(id=str(uuid4()), name="Server View Tenant")
    db.add(tenant)
    db.commit()
    set_database_tenant(db, tenant.id)
    profile = Mt5Profile(
        tenant_id=tenant.id,
        owner_id=tenant.id,
        label="Primary FX",
        login=555001,
        password_encrypted="encrypted",
        server="Test-Server",
        symbols_csv="EURUSD",
        volume_lots=0.1,
        is_active=True,
    )
    db.add_all([profile, TenantEntitlement(tenant_id=tenant.id, max_active_workers=2)])
    db.commit()
    return tenant, profile


@pytest.mark.postgres
def test_live_workers_view_groups_by_worker_id(postgres_db) -> None:
    """The server view reads live leases and their claimed jobs, read-only."""
    tenant, profile = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    lease = Mt5WorkerLeaseService(lease_seconds=60).acquire(
        postgres_db, scope, profile.id, "worker-a"
    )

    set_database_tenant(postgres_db, tenant.id)
    postgres_db.add(
        Mt5ExecutionJob(
            tenant_id=tenant.id,
            owner_id=tenant.id,
            profile_id=profile.id,
            client_order_id="view-1",
            execution_symbol="EURUSD",
            action="BUY",
            volume=0.01,
            status="CLAIMED",
            claimed_by_worker_id="worker-a",
            lease_fencing_token=lease.fencing_token,
            claimed_at=datetime.now(UTC),
        )
    )
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant.id)
    rows = UiProjectionService._live_workers(postgres_db, tenant.id)
    assert len(rows) == 1
    row = rows[0]
    assert row["worker_id"] == "worker-a"
    assert row["profile_id"] == profile.id
    assert row["profile_label"] == "Primary FX"
    assert row["fencing_token"] == 1
    assert row["claimed_jobs"] == 1
    assert 0 < row["expires_in_seconds"] <= 60
    assert row["heartbeat_age_seconds"] >= 0


@pytest.mark.postgres
def test_live_workers_view_hides_expired_leases(postgres_db) -> None:
    """An expired lease is not shown, so a stopped machine disappears."""
    tenant, profile = _setup_worker(postgres_db)
    scope = TenantScope(tenant_id=tenant.id)
    Mt5WorkerLeaseService(lease_seconds=60).acquire(
        postgres_db, scope, profile.id, "worker-a"
    )

    set_database_tenant(postgres_db, tenant.id)
    lease_row = postgres_db.scalar(
        select(Mt5WorkerLease).where(Mt5WorkerLease.profile_id == profile.id)
    )
    assert lease_row is not None
    lease_row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    postgres_db.add(lease_row)
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant.id)
    assert UiProjectionService._live_workers(postgres_db, tenant.id) == []
