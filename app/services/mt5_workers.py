from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Mt5Profile, Mt5WorkerLease, TenantEntitlement
from app.services.tenancy import TenantScope, set_database_tenant


class Mt5WorkerLeaseService:
    def __init__(self, lease_seconds: int = 60):
        self.lease_seconds = max(15, int(lease_seconds))

    def acquire(self, db: Session, scope: TenantScope, profile_id: int, worker_id: str) -> Mt5WorkerLease:
        set_database_tenant(db, scope.tenant_id)
        profile = db.scalar(select(Mt5Profile).where(Mt5Profile.id == profile_id, Mt5Profile.tenant_id == scope.tenant_id, Mt5Profile.is_active.is_(True)))
        if profile is None:
            raise ValueError("Active MT5 profile not found.")
        entitlement = db.get(TenantEntitlement, scope.tenant_id)
        active_leases = db.scalars(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == scope.tenant_id, Mt5WorkerLease.expires_at > datetime.now(UTC))).all()
        existing = next((item for item in active_leases if item.profile_id == profile_id), None)
        if existing is None and entitlement is not None and len(active_leases) >= entitlement.max_active_workers:
            raise PermissionError("Active worker quota reached for this tenant.")
        now = datetime.now(UTC)
        lease = db.scalar(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == scope.tenant_id, Mt5WorkerLease.profile_id == profile_id))
        if lease is not None and self._aware(lease.expires_at) > now and lease.worker_id != worker_id:
            raise PermissionError("The account worker lease is already held.")
        if lease is None:
            lease = Mt5WorkerLease(tenant_id=scope.tenant_id, profile_id=profile_id, worker_id=worker_id, fencing_token=1, acquired_at=now, heartbeat_at=now, expires_at=now + timedelta(seconds=self.lease_seconds))
        else:
            if lease.worker_id != worker_id:
                lease.fencing_token += 1
                lease.acquired_at = now
            lease.worker_id = worker_id
            lease.heartbeat_at = now
            lease.expires_at = now + timedelta(seconds=self.lease_seconds)
        db.add(lease)
        db.commit()
        db.refresh(lease)
        return lease

    def heartbeat(self, db: Session, scope: TenantScope, profile_id: int, worker_id: str, fencing_token: int) -> Mt5WorkerLease:
        lease = db.scalar(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == scope.tenant_id, Mt5WorkerLease.profile_id == profile_id))
        now = datetime.now(UTC)
        if lease is None or lease.worker_id != worker_id or lease.fencing_token != fencing_token or self._aware(lease.expires_at) <= now:
            raise PermissionError("Worker lease is missing, expired, or fenced.")
        lease.heartbeat_at = now
        lease.expires_at = now + timedelta(seconds=self.lease_seconds)
        db.add(lease)
        db.commit()
        db.refresh(lease)
        return lease

    def release(self, db: Session, scope: TenantScope, profile_id: int, worker_id: str, fencing_token: int) -> None:
        lease = db.scalar(select(Mt5WorkerLease).where(Mt5WorkerLease.tenant_id == scope.tenant_id, Mt5WorkerLease.profile_id == profile_id))
        if lease is None:
            return
        if lease.worker_id != worker_id or lease.fencing_token != fencing_token:
            raise PermissionError("Worker lease is fenced.")
        db.delete(lease)
        db.commit()

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
