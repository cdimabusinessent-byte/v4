from __future__ import annotations

import os
import shutil
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select

from app.models import RestoreDrillRecord, Tenant
from app.services.operations import OperationsService
from app.services.tenancy import TenantScope, set_database_tenant

pytestmark = pytest.mark.postgres


def _pg_tools_available() -> bool:
    """pg_dump/pg_restore from PATH, or from the configured command prefix."""
    if os.environ.get(OperationsService.PG_CLIENT_ENV["pg_dump"]) or os.environ.get(
        OperationsService.PG_CLIENT_ENV["pg_restore"]
    ):
        return True
    return bool(shutil.which("pg_dump") and shutil.which("pg_restore"))


@pytest.fixture(scope="function")
def scratch_database(postgres_admin_url):
    """An empty database that the drill restores into, dropped afterwards."""
    name = f"beacon_drill_{uuid4().hex[:8]}"
    admin = create_engine(postgres_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        yield postgres_admin_url.set(database=name)
    finally:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.dispose()


@pytest.mark.skipif(not _pg_tools_available(), reason="pg_dump and pg_restore are required")
def test_postgres_backup_and_restore_drill(postgres_db, postgres_admin_url, scratch_database, tmp_path):
    tenant = Tenant(id=str(uuid4()), name="Drill Tenant")
    postgres_db.add(tenant)
    postgres_db.commit()
    set_database_tenant(postgres_db, tenant.id)

    backup = tmp_path / "beacon.dump"
    service = OperationsService()
    result = service.run_postgres_restore_drill(
        postgres_db,
        TenantScope(tenant_id=tenant.id),
        source_url=postgres_admin_url.render_as_string(hide_password=False),
        restore_url=scratch_database.render_as_string(hide_password=False),
        backup=backup,
        actor="pytest",
    )

    assert result["status"] == "PASSED"
    assert result["source_tables"] == result["restored_tables"] > 0
    assert backup.exists() and backup.stat().st_size > 0
    record = postgres_db.scalar(select(RestoreDrillRecord).where(RestoreDrillRecord.id == result["id"]))
    assert record is not None
    assert record.tenant_id == tenant.id
    assert record.status == "PASSED"


@pytest.mark.skipif(not _pg_tools_available(), reason="pg_dump and pg_restore are required")
def test_restore_drill_refuses_a_non_empty_target(postgres_db, postgres_admin_url, tmp_path):
    """A target that already has tables must be rejected before any restore runs."""
    source = postgres_admin_url.render_as_string(hide_password=False)
    service = OperationsService()
    with pytest.raises(ValueError, match="must be empty"):
        service.run_postgres_restore_drill(
            postgres_db,
            TenantScope(tenant_id="local"),
            source_url=source,
            restore_url=source,
            backup=tmp_path / "refused.dump",
            actor="pytest",
        )
    assert not (tmp_path / "refused.dump").exists()
