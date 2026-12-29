from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AiCourseProgress, AppUser, Mt5Profile, Tenant, TenantAuditEvent
from app.models.intelligence import IntelligenceUserPreference
from app.services.rls import assert_rls_ready
from app.services.rls_manifest import RLS_TENANT_TABLES
from app.services.tenancy import set_database_tenant


def _create_tenant(db: Session, name: str) -> Tenant:
    tenant = Tenant(id=str(uuid4()), name=name)
    db.add(tenant)
    db.commit()
    return tenant


def _create_profile(db: Session, tenant_id: str, label: str, login: int) -> Mt5Profile:
    set_database_tenant(db, tenant_id)
    profile = Mt5Profile(
        tenant_id=tenant_id,
        label=label,
        login=login,
        password_encrypted="encrypted",
        server="Test-Server",
        symbols_csv="EURUSD",
        volume_lots=0.1,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    return profile


def _create_user(db: Session, tenant_id: str, email: str) -> AppUser:
    user = AppUser(
        public_id=f"public-{email}",
        tenant_id=tenant_id,
        owner_id=f"owner-{email}",
        email=email,
        display_name=email.split("@")[0],
        password_hash="x",
    )
    db.add(user)
    db.commit()
    return user


def _clear_tenant(db: Session) -> None:
    db.info.pop("tenant_id", None)
    db.commit()


@pytest.mark.postgres
def test_tenant_isolation_rls(postgres_db):
    """RLS isolates tenant-owned profile rows for the non-bypass app role."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")
    profile_a = _create_profile(postgres_db, tenant_a.id, "Profile A", 12345)
    profile_b = _create_profile(postgres_db, tenant_b.id, "Profile B", 67890)

    set_database_tenant(postgres_db, tenant_a.id)
    results_a = postgres_db.scalars(select(Mt5Profile)).all()
    assert [row.id for row in results_a] == [profile_a.id]
    assert results_a[0].tenant_id == tenant_a.id

    set_database_tenant(postgres_db, tenant_b.id)
    results_b = postgres_db.scalars(select(Mt5Profile)).all()
    assert [row.id for row in results_b] == [profile_b.id]
    assert results_b[0].tenant_id == tenant_b.id

    _clear_tenant(postgres_db)
    assert postgres_db.scalars(select(Mt5Profile)).all() == []


@pytest.mark.postgres
def test_cross_tenant_insert_is_rejected(postgres_db):
    """A tenant-scoped session cannot insert a row for another tenant."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(
        Mt5Profile(
            tenant_id=tenant_b.id,
            label="Wrong tenant",
            login=11111,
            password_encrypted="encrypted",
            server="Test-Server",
            volume_lots=0.1,
            is_active=False,
        )
    )
    with pytest.raises(DBAPIError):
        postgres_db.commit()
    postgres_db.rollback()


@pytest.mark.postgres
def test_intelligence_preferences_rls(postgres_db):
    """Tenant preferences are isolated by forced RLS."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(IntelligenceUserPreference(tenant_id=tenant_a.id, watchlist_json='["EURUSD"]'))
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_b.id)
    postgres_db.add(IntelligenceUserPreference(tenant_id=tenant_b.id, watchlist_json='["GBPUSD"]'))
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_a.id)
    rows_a = postgres_db.scalars(select(IntelligenceUserPreference)).all()
    assert [row.tenant_id for row in rows_a] == [tenant_a.id]

    set_database_tenant(postgres_db, tenant_b.id)
    rows_b = postgres_db.scalars(select(IntelligenceUserPreference)).all()
    assert [row.tenant_id for row in rows_b] == [tenant_b.id]

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(IntelligenceUserPreference(tenant_id=tenant_b.id, watchlist_json='["USDJPY"]'))
    with pytest.raises(DBAPIError):
        postgres_db.commit()
    postgres_db.rollback()

    _clear_tenant(postgres_db)
    assert postgres_db.scalars(select(IntelligenceUserPreference)).all() == []


@pytest.mark.postgres
def test_course_progress_rls(postgres_db):
    """Course progress is isolated by forced RLS and refuses a wrong tenant."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")
    user_a = _create_user(postgres_db, tenant_a.id, "course-a@example.com")
    user_b = _create_user(postgres_db, tenant_b.id, "course-b@example.com")

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(
        AiCourseProgress(
            tenant_id=tenant_a.id,
            user_id=user_a.id,
            course_id="forex_foundations",
            module_id="forex_basics",
            status="in_progress",
        )
    )
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_b.id)
    postgres_db.add(
        AiCourseProgress(
            tenant_id=tenant_b.id,
            user_id=user_b.id,
            course_id="forex_foundations",
            module_id="forex_basics",
            status="not_started",
        )
    )
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_a.id)
    rows_a = postgres_db.scalars(select(AiCourseProgress)).all()
    assert [row.tenant_id for row in rows_a] == [tenant_a.id]

    set_database_tenant(postgres_db, tenant_b.id)
    rows_b = postgres_db.scalars(select(AiCourseProgress)).all()
    assert [row.tenant_id for row in rows_b] == [tenant_b.id]

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(
        AiCourseProgress(
            tenant_id=tenant_b.id,
            user_id=user_b.id,
            course_id="forex_foundations",
            module_id="pips_lots_costs",
            status="in_progress",
        )
    )
    with pytest.raises(DBAPIError):
        postgres_db.commit()
    postgres_db.rollback()

    forced = postgres_db.execute(
        text(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE relname = 'ai_course_progress'"
        )
    ).one()
    assert forced == (True, True)

    _clear_tenant(postgres_db)
    assert postgres_db.scalars(select(AiCourseProgress)).all() == []


@pytest.mark.postgres
def test_tenant_audit_rls(postgres_db):
    """Audit events are isolated by the same tenant policy."""
    tenant_a = _create_tenant(postgres_db, "Tenant A")
    tenant_b = _create_tenant(postgres_db, "Tenant B")

    set_database_tenant(postgres_db, tenant_a.id)
    postgres_db.add(
        TenantAuditEvent(
            tenant_id=tenant_a.id,
            action="PROFILE_CREATED",
            resource_type="MT5_PROFILE",
            resource_id="1",
            result="SUCCESS",
        )
    )
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_b.id)
    postgres_db.add(
        TenantAuditEvent(
            tenant_id=tenant_b.id,
            action="PROFILE_DELETED",
            resource_type="MT5_PROFILE",
            resource_id="2",
            result="SUCCESS",
        )
    )
    postgres_db.commit()

    set_database_tenant(postgres_db, tenant_a.id)
    audits_a = postgres_db.scalars(select(TenantAuditEvent)).all()
    assert len(audits_a) == 1
    assert audits_a[0].tenant_id == tenant_a.id

    set_database_tenant(postgres_db, tenant_b.id)
    audits_b = postgres_db.scalars(select(TenantAuditEvent)).all()
    assert len(audits_b) == 1
    assert audits_b[0].tenant_id == tenant_b.id


@pytest.mark.postgres
def test_policy_manifest_matches_database(postgres_db):
    """Every table with an RLS policy is in the manifest and vice versa."""
    policy_tables = set(
        postgres_db.execute(
            text(
                "SELECT DISTINCT tablename FROM pg_policies "
                "WHERE schemaname = current_schema()"
            )
        ).scalars()
    )
    assert policy_tables == set(RLS_TENANT_TABLES)


@pytest.mark.postgres
def test_no_table_has_rls_without_a_policy(postgres_db):
    """A table with RLS and no policy silently hides every row.

    Supabase has an ``ensure_rls`` event trigger that turns RLS on for every
    new table in the public schema. A global table (no ``tenant_id``) then gets
    RLS with no policy, so ``beacon_app`` reads zero rows and cannot insert.
    Migration ``20261214_000033_global_tables_rls`` turns that off. This test
    fails if the state comes back, on any host, in any new table.
    """
    rows = postgres_db.execute(
        text(
            "SELECT c.relname "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() "
            "AND c.relkind = 'r' "
            "AND c.relrowsecurity "
            "AND NOT EXISTS ("
            "    SELECT 1 FROM pg_policies p "
            "    WHERE p.schemaname = n.nspname AND p.tablename = c.relname"
            ") "
            "ORDER BY c.relname"
        )
    ).scalars().all()

    assert rows == [], (
        "These tables have row level security with no policy, so the app role "
        f"cannot read or write them: {rows}"
    )


@pytest.mark.postgres
def test_startup_rls_guard_accepts_non_bypass_app_role(postgres_db):
    """The production startup guard passes for the migrated beacon_app role."""
    settings = Settings(
        database_url=str(postgres_db.get_bind().url),
        environment="production",
    )
    assert_rls_ready(postgres_db, settings)


@pytest.mark.postgres
def test_startup_rls_guard_rejects_superuser(postgres_admin_engine):
    """The guard fails closed when the connection bypasses RLS."""
    settings = Settings(
        database_url=str(postgres_admin_engine.url),
        environment="production",
    )
    with Session(postgres_admin_engine) as db:
        with pytest.raises(RuntimeError, match="superuser"):
            assert_rls_ready(db, settings)
