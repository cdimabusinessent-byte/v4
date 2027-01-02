from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    AccountRiskLedger,
    AlertDelivery,
    AppUser,
    BrokerFillJournal,
    BrokerPositionJournal,
    DeploymentEvidence,
    ExecutionCostObservation,
    ExecutionCostProfile,
    ExecutionRequest,
    LeaderboardEntry,
    MobileSession,
    Mt5ExecutionJob,
    Mt5Profile,
    Mt5WorkerLease,
    OperationalEvent,
    PositionManagementState,
    ResearchExperiment,
    RestoreDrillRecord,
    RiskControlEvent,
    RiskControlState,
    RiskDecisionRecord,
    SecretRotationRecord,
    StrategyTradeAttribution,
    Tenant,
    TenantAuditEvent,
    TenantCommand,
    TenantEntitlement,
    TenantMembership,
    TenantPrivacyRequest,
    TenantRuntimeState,
    Trade,
)
from app.services.notifications import notify
from app.services.tenancy import TenantScope, record_tenant_audit, set_database_tenant

# Tables that carry the tenant's own data. Each one has a tenant_id column.
# Audit events are kept after a delete (they are the legal record), but their
# free-text detail is emptied at delete time so no customer text survives.
_TENANT_TABLES: tuple[Any, ...] = (
    Trade,
    PositionManagementState,
    Mt5Profile,
    Mt5ExecutionJob,
    Mt5WorkerLease,
    RiskDecisionRecord,
    RiskControlEvent,
    AccountRiskLedger,
    ResearchExperiment,
    StrategyTradeAttribution,
    ExecutionRequest,
    BrokerFillJournal,
    BrokerPositionJournal,
    ExecutionCostObservation,
    ExecutionCostProfile,
    OperationalEvent,
    AlertDelivery,
    DeploymentEvidence,
    RestoreDrillRecord,
    SecretRotationRecord,
    TenantCommand,
    TenantRuntimeState,
    TenantEntitlement,
    LeaderboardEntry,
)

# Fields that must never leave the server in an export.
_SECRET_FIELDS = {
    "password_encrypted",
    "password_hash",
    "password",
    "token_hash",
    "ciphertext",
    "credentials",
}


def _row_to_dict(row: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for column in row.__table__.columns:
        if column.name in _SECRET_FIELDS:
            continue
        value = getattr(row, column.name)
        if isinstance(value, datetime):
            value = value.isoformat()
        out[column.name] = value
    return out


class PrivacyService:
    """Process tenant privacy requests: export the tenant's data, or delete it.

    A request starts PENDING. Processing moves it to PROCESSING, then to
    COMPLETED or FAILED. Re-processing a completed request is a no-op, so a
    second call never repeats the work.
    """

    def __init__(self, export_dir: Path | None = None, export_retention_days: int = 30):
        self.export_dir = export_dir
        self.export_retention_days = max(1, int(export_retention_days))

    def process_request(self, db: Session, request_id: int, scope: TenantScope) -> dict[str, Any]:
        """Run one PENDING request for the caller's tenant. Returns its state."""
        set_database_tenant(db, scope.tenant_id)
        item = db.get(TenantPrivacyRequest, request_id)
        if item is None or item.tenant_id != scope.tenant_id:
            raise ValueError("Privacy request not found.")
        if item.status in {"COMPLETED", "FAILED"}:
            return self._state(item)
        if item.status != "PENDING":
            raise ValueError(f"Privacy request is {item.status}; it cannot be processed again.")

        item.status = "PROCESSING"
        db.add(item)
        db.commit()
        db.refresh(item)

        request_type = (item.request_type or "").strip().upper()
        try:
            if request_type == "EXPORT":
                archive = self._build_export(db, scope.tenant_id)
                self._save_export(archive, item)
            elif request_type == "DELETE":
                self._delete_tenant_data(db, scope)
            else:
                raise ValueError(f"Unknown privacy request type: {request_type}")
        except Exception as exc:
            db.rollback()
            set_database_tenant(db, scope.tenant_id)
            item = db.get(TenantPrivacyRequest, request_id)
            if item is not None:
                item.status = "FAILED"
                db.add(item)
                db.commit()
                db.refresh(item)
            record_tenant_audit(
                db,
                scope,
                action=f"PRIVACY_{request_type or 'UNKNOWN'}_FAILED",
                resource_type="PRIVACY_REQUEST",
                resource_id=request_id,
                result="FAILURE",
                details={"error": str(exc)[:200]},
            )
            notify(
                db,
                scope.tenant_id,
                "Privacy request failed",
                "Your privacy request could not finish. Ask support for help.",
                "PRIVACY",
            )
            db.commit()
            raise

        item.status = "COMPLETED"
        item.completed_at = datetime.now(UTC)
        db.add(item)
        db.commit()
        db.refresh(item)
        record_tenant_audit(
            db,
            scope,
            action=f"PRIVACY_{request_type}_COMPLETED",
            resource_type="PRIVACY_REQUEST",
            resource_id=request_id,
            details={"artifact_reference": item.artifact_reference},
        )
        if request_type == "EXPORT":
            title = "Data export ready"
            body = "Your data export is ready. Ask support if you need the file link."
        elif request_type == "DELETE":
            title = "Data deleted"
            body = "Your workspace data was deleted as you asked."
        else:
            title = "Privacy request done"
            body = "Your privacy request finished."
        notify(db, scope.tenant_id, title, body, "PRIVACY")
        db.commit()
        return self._state(item)

    def process_pending(self, db: Session, scope: TenantScope, limit: int = 50) -> list[dict[str, Any]]:
        """Process every PENDING request of the caller's tenant, oldest first."""
        set_database_tenant(db, scope.tenant_id)
        ids = db.scalars(
            select(TenantPrivacyRequest.id)
            .where(
                TenantPrivacyRequest.tenant_id == scope.tenant_id,
                TenantPrivacyRequest.status == "PENDING",
            )
            .order_by(TenantPrivacyRequest.requested_at.asc(), TenantPrivacyRequest.id.asc())
            .limit(max(1, limit))
        ).all()
        return [self.process_request(db, int(item), scope) for item in ids]

    def _build_export(self, db: Session, tenant_id: str) -> dict[str, Any]:
        tenant = db.get(Tenant, tenant_id)
        archive: dict[str, Any] = {
            "tenant_id": tenant_id,
            "tenant": _row_to_dict(tenant) if tenant is not None else None,
            "exported_at": datetime.now(UTC).isoformat(),
            "tables": {},
        }
        for table in _TENANT_TABLES:
            rows = db.scalars(select(table).where(table.tenant_id == tenant_id)).all()
            archive["tables"][table.__tablename__] = [_row_to_dict(row) for row in rows]
        # Audit events are the tenant's visible history; export them in full
        # except the free-text detail, which can hold operational notes.
        audits = db.scalars(
            select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == tenant_id)
        ).all()
        audit_rows = []
        for row in audits:
            item = _row_to_dict(row)
            item["details_json"] = "{}"
            audit_rows.append(item)
        archive["tables"]["tenant_audit_events"] = audit_rows
        # Risk control state is keyed by scope; the tenant's own row is
        # "tenant:<id>:emergency_entry_halt".
        tenant_scope = f"tenant:{tenant_id}:emergency_entry_halt"
        risk_states = db.scalars(
            select(RiskControlState).where(RiskControlState.scope == tenant_scope)
        ).all()
        archive["tables"]["risk_control_state"] = [_row_to_dict(row) for row in risk_states]
        return archive

    def _save_export(self, archive: dict[str, Any], item: TenantPrivacyRequest) -> None:
        payload = json.dumps(archive, sort_keys=True, default=str).encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        item.artifact_reference = f"export:{item.id}:sha256:{digest}"
        item.completed_at = datetime.now(UTC)
        if self.export_dir is None:
            return
        self.export_dir.mkdir(parents=True, exist_ok=True)
        expires_at = datetime.now(UTC) + timedelta(days=self.export_retention_days)
        filename = f"privacy-export-{item.id}-{digest[:12]}.json"
        (self.export_dir / filename).write_bytes(payload)
        item.artifact_reference = (
            f"file:{filename}:sha256:{digest}:expires:{expires_at.isoformat()}"
        )

    def _delete_tenant_data(self, db: Session, scope: TenantScope) -> None:
        tenant_id = scope.tenant_id
        # Order matters: child rows first, then the profiles they point at.
        # Leaderboard entries must leave the public board at once.
        db.execute(delete(LeaderboardEntry).where(LeaderboardEntry.tenant_id == tenant_id))
        ordered = (
            StrategyTradeAttribution,
            PositionManagementState,
            Mt5ExecutionJob,
            Mt5WorkerLease,
            Trade,
            AlertDelivery,
            OperationalEvent,
            DeploymentEvidence,
            RestoreDrillRecord,
            SecretRotationRecord,
            ExecutionCostObservation,
            ExecutionCostProfile,
            ExecutionRequest,
            BrokerFillJournal,
            BrokerPositionJournal,
        )
        for table in ordered:
            db.execute(delete(table).where(table.tenant_id == tenant_id))
        # Profiles last among tenant rows: jobs and leases reference them.
        db.execute(delete(Mt5Profile).where(Mt5Profile.tenant_id == tenant_id))
        for table in (
            RiskDecisionRecord,
            RiskControlEvent,
            AccountRiskLedger,
            ResearchExperiment,
            TenantCommand,
            TenantRuntimeState,
            TenantEntitlement,
        ):
            db.execute(delete(table).where(table.tenant_id == tenant_id))
        # Sessions die with the tenant. MobileSession has no reliable tenant
        # link for legacy rows, so match on the user ids of this tenant too.
        user_ids = db.scalars(select(MobileSession.user_id).where(MobileSession.tenant_id == tenant_id)).all()
        db.execute(delete(MobileSession).where(MobileSession.tenant_id == tenant_id))
        if user_ids:
            db.execute(delete(MobileSession).where(MobileSession.user_id.in_(user_ids)))
        # Memberships go. Users stay as closed, anonymised rows so audit and
        # privacy-request history keep valid links; they can no longer sign in.
        db.execute(delete(TenantMembership).where(TenantMembership.tenant_id == tenant_id))
        for user in db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id)).all():
            user.is_active = False
            user.email = f"deleted-{user.id}@deleted.invalid"
            user.display_name = "Deleted user"
            user.password_hash = "deleted"
            db.add(user)
        for row in db.scalars(select(TenantAuditEvent).where(TenantAuditEvent.tenant_id == tenant_id)).all():
            row.details_json = "{}"
            db.add(row)
        tenant = db.get(Tenant, tenant_id)
        if tenant is not None:
            tenant.status = "DELETED"
            tenant.name = "Deleted tenant"
            db.add(tenant)

    @staticmethod
    def _state(item: TenantPrivacyRequest) -> dict[str, Any]:
        return {
            "id": item.id,
            "request_type": item.request_type,
            "status": item.status,
            "artifact_reference": item.artifact_reference,
            "requested_at": item.requested_at.isoformat() if item.requested_at else None,
            "completed_at": item.completed_at.isoformat() if item.completed_at else None,
        }
