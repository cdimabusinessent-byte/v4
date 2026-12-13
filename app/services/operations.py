from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Union

from sqlalchemy import create_engine, desc, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.models import AlertDelivery, DeploymentEvidence, OperationalEvent, RestoreDrillRecord, SecretRotationRecord
from app.services.tenancy import PlatformScope, TenantScope


Scope = Union[TenantScope, PlatformScope]


class OperationsService:
    DEPLOYMENT_STAGES = (
        "HISTORICAL_BACKTESTING", "OUT_OF_SAMPLE_VALIDATION", "WALK_FORWARD_TESTING",
        "MONTE_CARLO_STRESS", "PAPER_TRADING", "CONTROLLED_LIVE", "GRADUAL_SCALING",
    )

    def record_event(
        self,
        db: Session,
        scope: Scope,
        *,
        category: str,
        severity: str,
        message: str,
        actor: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not message.strip():
            raise ValueError("Operational event message is required.")
        row = OperationalEvent(
            tenant_id=scope.tenant_id,
            category=category.strip().upper(),
            severity=severity.strip().upper(),
            status="OPEN",
            message=message.strip(),
            details_json=json.dumps(details or {}, sort_keys=True, default=str),
            actor=actor.strip()[:128],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return self._event(row)

    def resolve_event(self, db: Session, scope: Scope, event_id: int, actor: str) -> dict[str, Any]:
        statement = select(OperationalEvent).where(
            OperationalEvent.id == event_id,
            OperationalEvent.tenant_id == scope.tenant_id,
        )
        row = db.scalar(statement)
        if row is None:
            raise ValueError("Operational event not found.")
        row.status = "RESOLVED"
        row.resolved_at = datetime.now(UTC)
        row.details_json = json.dumps({**json.loads(row.details_json or "{}"), "resolved_by": actor})
        db.commit()
        db.refresh(row)
        return self._event(row)

    def list_events(self, db: Session, scope: Scope, limit: int = 100) -> list[dict[str, Any]]:
        statement = select(OperationalEvent).where(OperationalEvent.tenant_id == scope.tenant_id)
        rows = db.scalars(statement.order_by(desc(OperationalEvent.created_at)).limit(limit)).all()
        return [self._event(row) for row in rows]

    async def route_alert(self, db: Session, scope: Scope, *, event_id: int | None, message: str, notifier: Any) -> dict[str, Any]:
        destination = "telegram-configured-recipients"
        row = AlertDelivery(
            tenant_id=scope.tenant_id,
            event_id=event_id,
            channel="TELEGRAM",
            destination_hash=hashlib.sha256(destination.encode()).hexdigest(),
            status="PENDING",
            attempts=0,
            payload_json=json.dumps({"message": message}, sort_keys=True),
        )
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

    def list_alerts(self, db: Session, scope: Scope, limit: int = 100) -> list[dict[str, Any]]:
        statement = select(AlertDelivery).where(AlertDelivery.tenant_id == scope.tenant_id)
        rows = db.scalars(statement.order_by(desc(AlertDelivery.created_at)).limit(limit)).all()
        return [self._alert(row) for row in rows]

    def record_deployment_evidence(self, db: Session, scope: Scope, *, stage: str, status: str, details: dict[str, Any], actor: str) -> dict[str, Any]:
        stage = stage.strip().upper()
        status = status.strip().upper()
        if stage not in self.DEPLOYMENT_STAGES or status not in {"PASSED", "FAILED"}:
            raise ValueError("Invalid deployment stage or evidence status.")
        index = self.DEPLOYMENT_STAGES.index(stage)
        if status == "PASSED" and index > 0:
            prior = self.DEPLOYMENT_STAGES[index - 1]
            if db.scalar(select(DeploymentEvidence).where(DeploymentEvidence.stage == prior, DeploymentEvidence.status == "PASSED", DeploymentEvidence.tenant_id == scope.tenant_id).limit(1)) is None:
                raise ValueError(f"Deployment stage {prior} must pass first.")
        canonical = json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)
        row = DeploymentEvidence(
            tenant_id=scope.tenant_id,
            stage=stage,
            status=status,
            evidence_hash=hashlib.sha256(canonical.encode()).hexdigest(),
            details_json=canonical,
            actor=actor.strip()[:128],
        )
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
        scope: Scope,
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
            tenant_id=scope.tenant_id,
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

    PG_CLIENT_ENV = {"pg_dump": "BEACON_PG_DUMP_BIN", "pg_restore": "BEACON_PG_RESTORE_BIN"}

    @staticmethod
    def _pg_client_command(name: str) -> list[str]:
        """Find the PostgreSQL client tool, or use the configured command prefix."""
        override = os.environ.get(OperationsService.PG_CLIENT_ENV[name], "").strip()
        if override:
            tokens = shlex.split(override, posix=os.name != "nt")
            return [token[1:-1] if len(token) > 1 and token[0] == token[-1] == '"' else token for token in tokens]
        found = shutil.which(name)
        if not found:
            raise RuntimeError(
                f"{name} was not found. Install the PostgreSQL client tools or set "
                f"{OperationsService.PG_CLIENT_ENV[name]} to the full command."
            )
        return [found]

    @staticmethod
    def _pg_version_major(text: str) -> int | None:
        """Read the major version from pg_dump/pg_restore --version output."""
        match = re.search(r"(\d+)\.\d+", text)
        return int(match.group(1)) if match else None

    @staticmethod
    def _pg_client_major(command: list[str]) -> int | None:
        """Ask a client tool for its version. Any failure returns None."""
        try:
            done = subprocess.run([*command, "--version"], capture_output=True, check=False)
        except OSError:
            return None
        if done.returncode != 0:
            return None
        return OperationsService._pg_version_major(done.stdout.decode(errors="replace"))

    @staticmethod
    def _pg_server_major(database_url: str) -> int | None:
        """Ask the server for its major version. Any failure returns None."""
        try:
            url = make_url(database_url)
            if url.drivername == "postgresql":
                # The project installs psycopg 3, not psycopg2.
                url = url.set(drivername="postgresql+psycopg")
            engine = create_engine(url)
            try:
                with engine.connect() as connection:
                    version_number = connection.exec_driver_sql("SHOW server_version_num").scalar_one()
            finally:
                engine.dispose()
        except Exception:
            return None
        try:
            return int(version_number) // 10000
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _pg_connection(database_url: str) -> tuple[list[str], dict[str, str]]:
        """Turn a database URL into client arguments. The password goes in the environment, not argv."""
        url = make_url(database_url)
        if not url.drivername.startswith("postgresql"):
            raise ValueError("PostgreSQL backup and restore require a postgresql:// database URL.")
        if not url.database:
            raise ValueError("The PostgreSQL database URL must include a database name.")
        arguments = [
            "--host", url.host or "localhost",
            "--port", str(url.port or 5432),
            "--username", url.username or "postgres",
            "--dbname", url.database,
        ]
        environment = {"PGPASSWORD": url.password} if url.password else {}
        return arguments, environment

    @staticmethod
    def backup_and_verify_postgres(database_url: str, destination: Path) -> dict[str, Any]:
        """Write a custom-format pg_dump and prove it can be read back."""
        destination = destination.resolve()
        if destination.exists():
            raise ValueError("PostgreSQL backup destination must not already exist.")
        connection_args, connection_env = OperationsService._pg_connection(database_url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".partial")
        with partial.open("wb") as handle:
            dump = subprocess.run(
                [*OperationsService._pg_client_command("pg_dump"), *connection_args, "--format=custom"],
                stdout=handle,
                stderr=subprocess.PIPE,
                env={**os.environ, **connection_env},
                check=False,
            )
        if dump.returncode != 0:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"pg_dump failed: {dump.stderr.decode(errors='replace')[:2000]}")
        with partial.open("rb") as handle:
            listing = subprocess.run(
                [*OperationsService._pg_client_command("pg_restore"), "--list"],
                stdin=handle,
                capture_output=True,
                env={**os.environ, **connection_env},
                check=False,
            )
        if listing.returncode != 0:
            partial.unlink(missing_ok=True)
            raise RuntimeError(f"Backup listing failed: {listing.stderr.decode(errors='replace')[:2000]}")
        table_data = [line for line in listing.stdout.decode(errors="replace").splitlines() if " TABLE DATA " in line]
        if not table_data:
            partial.unlink(missing_ok=True)
            raise RuntimeError("PostgreSQL backup contains no table data.")
        partial.replace(destination)
        return {
            "destination": str(destination),
            "bytes": destination.stat().st_size,
            "tables": len(table_data),
            "sha256": OperationsService._file_fingerprint(destination),
        }

    @staticmethod
    def restore_postgres(database_url: str, backup: Path) -> dict[str, Any]:
        """Restore a custom-format backup into an empty database."""
        backup = backup.resolve()
        if not backup.exists():
            raise ValueError("PostgreSQL backup file does not exist.")
        connection_args, connection_env = OperationsService._pg_connection(database_url)
        # A newer client sends settings the older server rejects, for example
        # "SET transaction_timeout" from a version 17 client into a version 16
        # server. Check first so the error names the real cause.
        client_major = OperationsService._pg_client_major(OperationsService._pg_client_command("pg_restore"))
        server_major = OperationsService._pg_server_major(database_url)
        if client_major and server_major and client_major > server_major:
            raise RuntimeError(
                f"pg_restore {client_major} cannot restore into PostgreSQL {server_major}. "
                "Use PostgreSQL client tools with the same major version as the server, or set "
                f"{OperationsService.PG_CLIENT_ENV['pg_restore']} to the matching pg_restore."
            )
        with backup.open("rb") as handle:
            restore = subprocess.run(
                [
                    *OperationsService._pg_client_command("pg_restore"),
                    *connection_args,
                    "--no-owner",
                    "--no-privileges",
                    "--exit-on-error",
                ],
                stdin=handle,
                capture_output=True,
                env={**os.environ, **connection_env},
                check=False,
            )
        if restore.returncode != 0:
            raise RuntimeError(f"pg_restore failed: {restore.stderr.decode(errors='replace')[:2000]}")
        return {"backup": str(backup), "restored": True}

    def run_postgres_restore_drill(
        self,
        db: Session,
        scope: Scope,
        *,
        source_url: str,
        restore_url: str,
        backup: Path,
        actor: str,
    ) -> dict[str, Any]:
        """Dump the source, restore into an empty target, and compare row counts."""
        backup = backup.resolve()
        if backup.exists():
            raise ValueError("Restore drill backup path must not already exist.")
        if self._postgres_snapshot(restore_url)["tables"]:
            raise ValueError("Restore drill target database must be empty.")
        backup_result = self.backup_and_verify_postgres(source_url, backup)
        self.restore_postgres(restore_url, backup)
        source_summary = self._postgres_snapshot(source_url)
        restored_summary = self._postgres_snapshot(restore_url)
        status = "PASSED" if source_summary["row_counts"] == restored_summary["row_counts"] else "FAILED"
        row = RestoreDrillRecord(
            tenant_id=scope.tenant_id,
            status=status,
            source_fingerprint=hashlib.sha256(json.dumps(source_summary, sort_keys=True).encode()).hexdigest(),
            backup_fingerprint=backup_result["sha256"],
            source_tables=source_summary["tables"],
            restored_tables=restored_summary["tables"],
            details_json=json.dumps(
                {
                    "engine": "postgresql",
                    "backup_bytes": backup_result["bytes"],
                    "archive_tables": backup_result["tables"],
                    "source": source_summary,
                    "restored": restored_summary,
                },
                sort_keys=True,
            ),
            actor=actor[:128],
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {"id": row.id, "status": row.status, "source_tables": row.source_tables, "restored_tables": row.restored_tables}

    @staticmethod
    def _postgres_snapshot(database_url: str) -> dict[str, Any]:
        """Read table names and row counts without changing anything."""
        url = make_url(database_url)
        if url.drivername == "postgresql":
            # The project installs psycopg 3, not psycopg2. A bare
            # postgresql:// URL must not fall back to the missing driver.
            url = url.set(drivername="postgresql+psycopg")
        engine = create_engine(url, pool_pre_ping=True)
        try:
            names = sorted(inspect(engine).get_table_names(schema="public"))
            with engine.connect() as connection:
                row_counts = {
                    name: int(connection.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar_one())
                    for name in names
                }
        finally:
            engine.dispose()
        return {"tables": len(names), "row_counts": row_counts}

    def record_secret_rotation(
        self,
        db: Session,
        scope: Scope,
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
            tenant_id=scope.tenant_id,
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