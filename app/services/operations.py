from __future__ import annotations

import hashlib
import json
import sqlite3
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select, text
from sqlalchemy.orm import Session

from app.models import AlertDelivery, DeploymentEvidence, OperationalEvent, RestoreDrillRecord, SecretRotationRecord


class OperationsService:
    DEPLOYMENT_STAGES = (
        "HISTORICAL_BACKTESTING", "OUT_OF_SAMPLE_VALIDATION", "WALK_FORWARD_TESTING",
        "MONTE_CARLO_STRESS", "PAPER_TRADING", "CONTROLLED_LIVE", "GRADUAL_SCALING",
    )

    def record_event(
        self,
        db: Session,
        *,
        category: str,
        severity: str,
        message: str,
        actor: str,
        details: dict[str, Any] | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        if not message.strip():
            raise ValueError("Operational event message is required.")
        row = OperationalEvent(category=category.strip().upper(), severity=severity.strip().upper(), status="OPEN", message=message.strip(), details_json=json.dumps(details or {}, sort_keys=True, default=str), actor=actor.strip()[:128])
        if tenant_id is not None:
            row.tenant_id = tenant_id
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._event(row)

    def resolve_event(self, db: Session, event_id: int, actor: str, tenant_id: str | None = None) -> dict[str, Any]:
        statement = select(OperationalEvent).where(OperationalEvent.id == event_id)
        if tenant_id is not None:
            statement = statement.where(OperationalEvent.tenant_id == tenant_id)
        row = db.scalar(statement)
        if row is None:
            raise ValueError("Operational event not found.")
        row.status = "RESOLVED"
        row.resolved_at = datetime.now(UTC)
        row.details_json = json.dumps({**json.loads(row.details_json or "{}"), "resolved_by": actor})
        db.commit()
        db.refresh(row)
        return self._event(row)

    def list_events(self, db: Session, limit: int = 100, tenant_id: str | None = None) -> list[dict[str, Any]]:
        statement = select(OperationalEvent)
        if tenant_id is not None:
            statement = statement.where(OperationalEvent.tenant_id == tenant_id)
        rows = db.scalars(statement.order_by(desc(OperationalEvent.created_at)).limit(limit)).all()
        return [self._event(row) for row in rows]

    async def route_alert(self, db: Session, *, event_id: int | None, message: str, notifier: Any, tenant_id: str | None = None) -> dict[str, Any]:
        destination = "telegram-configured-recipients"
        row = AlertDelivery(
            event_id=event_id,
            channel="TELEGRAM",
            destination_hash=hashlib.sha256(destination.encode()).hexdigest(),
            status="PENDING",
            attempts=0,
            payload_json=json.dumps({"message": message}, sort_keys=True),
        )
        if tenant_id is not None:
            row.tenant_id = tenant_id
        db.add(row)
        db.commit()
        db.refresh(row)
        row.attempts += 1
        row.last_attempt_at = datetime.now(UTC)
        try:
            delivered = await notifier.send_operational_alert(message)
            row.status = "DELIVERED" if delivered > 0 else "SKIPPED_DISABLED"
            row.delivered_at = datetime.now(UTC) if delivered > 0 else None
        except Exception as exc:
            row.status = "FAILED"
            row.last_error = str(exc)[:2000]
        db.commit()
        db.refresh(row)
        return self._alert(row)

    def list_alerts(self, db: Session, limit: int = 100, tenant_id: str | None = None) -> list[dict[str, Any]]:
        statement = select(AlertDelivery)
        if tenant_id is not None:
            statement = statement.where(AlertDelivery.tenant_id == tenant_id)
        rows = db.scalars(statement.order_by(desc(AlertDelivery.created_at)).limit(limit)).all()
        return [self._alert(row) for row in rows]

    def record_deployment_evidence(self, db: Session, *, stage: str, status: str, details: dict[str, Any], actor: str) -> dict[str, Any]:
        stage = stage.strip().upper()
        status = status.strip().upper()
        if stage not in self.DEPLOYMENT_STAGES or status not in {"PASSED", "FAILED"}:
            raise ValueError("Invalid deployment stage or evidence status.")
        index = self.DEPLOYMENT_STAGES.index(stage)
        if status == "PASSED" and index > 0:
            prior = self.DEPLOYMENT_STAGES[index - 1]
            if db.scalar(select(DeploymentEvidence).where(DeploymentEvidence.stage == prior, DeploymentEvidence.status == "PASSED").limit(1)) is None:
                raise ValueError(f"Deployment stage {prior} must pass first.")
        canonical = json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)
        row = DeploymentEvidence(stage=stage, status=status, evidence_hash=hashlib.sha256(canonical.encode()).hexdigest(), details_json=canonical, actor=actor.strip()[:128])
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"id": row.id, "stage": row.stage, "status": row.status, "evidence_hash": row.evidence_hash, "details": json.loads(row.details_json), "actor": row.actor, "created_at": row.created_at.isoformat()}

    @staticmethod
    def backup_and_verify_sqlite(source: Path, destination: Path) -> dict[str, Any]:
        source, destination = source.resolve(), destination.resolve()
        if source == destination:
            raise ValueError("Backup destination must differ from source.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        source_db = sqlite3.connect(source)
        backup_db = sqlite3.connect(destination)
        try:
            source_db.backup(backup_db)
        finally:
            source_db.close()
            backup_db.close()
        verification_db = sqlite3.connect(destination)
        try:
            integrity = verification_db.execute("PRAGMA integrity_check").fetchone()
            tables = verification_db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        finally:
            verification_db.close()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError("SQLite backup integrity verification failed.")
        return {"source": str(source), "destination": str(destination), "integrity": "ok", "tables": tables}

    def run_sqlite_restore_drill(
        self,
        db: Session,
        *,
        source: Path,
        backup: Path,
        restore_target: Path,
        actor: str,
    ) -> dict[str, Any]:
        source, backup, restore_target = source.resolve(), backup.resolve(), restore_target.resolve()
        if restore_target.exists():
            raise ValueError("Restore drill target must not already exist.")
        backup_result = self.backup_and_verify_sqlite(source, backup)
        shutil.copy2(backup, restore_target)
        source_summary = self._sqlite_summary(source)
        restored_summary = self._sqlite_summary(restore_target)
        status = "PASSED" if source_summary == restored_summary else "FAILED"
        row = RestoreDrillRecord(
            status=status,
            source_fingerprint=self._file_fingerprint(source),
            backup_fingerprint=self._file_fingerprint(backup),
            source_tables=source_summary["tables"],
            restored_tables=restored_summary["tables"],
            details_json=json.dumps(
                {"backup_integrity": backup_result["integrity"], "source": source_summary, "restored": restored_summary},
                sort_keys=True,
            ),
            actor=actor[:128],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"id": row.id, "status": row.status, "source_tables": row.source_tables, "restored_tables": row.restored_tables}

    def record_secret_rotation(
        self,
        db: Session,
        *,
        secret_name: str,
        previous_fingerprint: str,
        new_fingerprint: str,
        evidence_reference: str,
        actor: str,
    ) -> dict[str, Any]:
        fingerprints = (previous_fingerprint.strip().lower(), new_fingerprint.strip().lower())
        if any(len(value) != 64 or any(char not in "0123456789abcdef" for char in value) for value in fingerprints):
            raise ValueError("Secret fingerprints must be SHA-256 hex digests; raw secrets are forbidden.")
        if fingerprints[0] == fingerprints[1]:
            raise ValueError("Secret rotation must change the fingerprint.")
        row = SecretRotationRecord(
            secret_name=secret_name.strip().upper(),
            previous_fingerprint=fingerprints[0],
            new_fingerprint=fingerprints[1],
            evidence_reference=evidence_reference.strip()[:255],
            actor=actor[:128],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"id": row.id, "secret_name": row.secret_name, "actor": row.actor, "rotated_at": row.rotated_at.isoformat()}

    @staticmethod
    def database_readiness(db: Session, *, production: bool) -> dict[str, Any]:
        dialect = db.get_bind().dialect.name
        db.execute(text("SELECT 1"))
        ready = not production or dialect == "postgresql"
        return {"ready": ready, "dialect": dialect, "connectivity": "ok", "production_postgresql": dialect == "postgresql"}

    @staticmethod
    def _sqlite_summary(path: Path) -> dict[str, Any]:
        connection = sqlite3.connect(path)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            row_counts = {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}
        finally:
            connection.close()
        return {"integrity": integrity, "tables": len(tables), "row_counts": row_counts}

    @staticmethod
    def _file_fingerprint(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _event(row: OperationalEvent) -> dict[str, Any]:
        return {"id": row.id, "tenant_id": row.tenant_id, "category": row.category, "severity": row.severity, "status": row.status, "message": row.message, "details": json.loads(row.details_json or "{}"), "actor": row.actor, "created_at": row.created_at.isoformat(), "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None}

    @staticmethod
    def _alert(row: AlertDelivery) -> dict[str, Any]:
        return {"id": row.id, "event_id": row.event_id, "channel": row.channel, "status": row.status, "attempts": row.attempts, "last_error": row.last_error, "created_at": row.created_at.isoformat(), "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None}
