from pathlib import Path
import sqlite3
import hashlib
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Base
from app.services.operations import OperationsService
from app.services.tenancy import TenantScope


def test_live_production_requires_postgresql() -> None:
    settings = Settings(
        environment="production",
        live_trading_armed=True,
        dry_run=False,
        database_url="sqlite:///unsafe.db",
        execution_provider="mt5",
        mt5_login=123,
        mt5_password="test",
        mt5_server="test",
    )
    try:
        settings.validate_live_trading_configuration()
    except ValueError as exc:
        assert "requires PostgreSQL" in str(exc)
    else:
        raise AssertionError("Live production accepted SQLite")


def test_incident_and_ordered_deployment_evidence_are_durable() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = OperationsService()
    scope = TenantScope(tenant_id="local")
    with Session(engine) as db:
        event = service.record_event(db, scope, category="BROKER", severity="CRITICAL", message="Reconciliation mismatch", actor="operator")
        assert event["status"] == "OPEN"
        assert service.resolve_event(db, scope, event["id"], "operator")["status"] == "RESOLVED"
        first = service.record_deployment_evidence(db, scope, stage="HISTORICAL_BACKTESTING", status="PASSED", details={"suite": "123 passed"}, actor="operator")
        assert len(first["evidence_hash"]) == 64
        try:
            service.record_deployment_evidence(db, scope, stage="WALK_FORWARD_TESTING", status="PASSED", details={}, actor="operator")
        except ValueError as exc:
            assert "OUT_OF_SAMPLE_VALIDATION" in str(exc)
        else:
            raise AssertionError("Deployment stage ordering was bypassed")


def test_sqlite_backup_is_verified() -> None:
    source = Path("test_operations_source.db").resolve()
    backup = Path("test_operations_backup.db").resolve()
    try:
        connection = sqlite3.connect(source)
        try:
            connection.execute("CREATE TABLE verification (id INTEGER PRIMARY KEY)")
            connection.commit()
        finally:
            connection.close()
        result = OperationsService.backup_and_verify_sqlite(source, backup)
        assert result["integrity"] == "ok"
        assert result["tables"] > 0
    finally:
        source.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)


def test_restore_drill_compares_restored_data_and_records_evidence() -> None:
    source = Path("test_restore_source.db").resolve()
    backup = Path("test_restore_backup.db").resolve()
    restored = Path("test_restore_target.db").resolve()
    try:
        connection = sqlite3.connect(source)
        connection.execute("CREATE TABLE verification (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO verification(value) VALUES ('ok')")
        connection.commit()
        connection.close()
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        scope = TenantScope(tenant_id="local")
        with Session(engine) as db:
            result = OperationsService().run_sqlite_restore_drill(
                db, scope, source=source, backup=backup, restore_target=restored, actor="operator"
            )
            assert result["status"] == "PASSED"
            assert result["source_tables"] == result["restored_tables"] == 1
    finally:
        source.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        restored.unlink(missing_ok=True)


def test_secret_rotation_accepts_fingerprints_but_rejects_raw_values() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = OperationsService()
    scope = TenantScope(tenant_id="local")
    with Session(engine) as db:
        result = service.record_secret_rotation(
            db, scope,
            secret_name="MT5_PASSWORD",
            previous_fingerprint=hashlib.sha256(b"old").hexdigest(),
            new_fingerprint=hashlib.sha256(b"new").hexdigest(),
            evidence_reference="change-123",
            actor="operator",
        )
        assert result["secret_name"] == "MT5_PASSWORD"
        with pytest.raises(ValueError, match="fingerprints"):
            service.record_secret_rotation(
                db, scope,
                secret_name="BAD",
                previous_fingerprint="raw-secret",
                new_fingerprint="other-raw-secret",
                evidence_reference="bad",
                actor="operator",
            )


@pytest.mark.asyncio
async def test_alert_delivery_is_durable_even_when_channel_disabled() -> None:
    class DisabledNotifier:
        async def send_operational_alert(self, message: str) -> int:
            return 0

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = OperationsService()
    scope = TenantScope(tenant_id="local")
    with Session(engine) as db:
        result = await service.route_alert(
            db, scope, event_id=None, message="test alert", notifier=DisabledNotifier()
        )
        assert result["status"] == "SKIPPED_DISABLED"
        assert result["attempts"] == 1
        assert len(service.list_alerts(db, scope)) == 1


def test_database_readiness_fails_production_sqlite() -> None:
    engine = create_engine("sqlite:///:memory:")
    with Session(engine) as db:
        assert OperationsService.database_readiness(db, production=False)["ready"] is True
        assert OperationsService.database_readiness(db, production=True)["ready"] is False


def test_pg_version_major_reads_client_version_output() -> None:
    assert OperationsService._pg_version_major("pg_restore (PostgreSQL) 16.16\n") == 16
    assert OperationsService._pg_version_major("pg_dump (PostgreSQL) 17.2 (Ubuntu 17.2-1)\n") == 17
    assert OperationsService._pg_version_major("no version here") is None
