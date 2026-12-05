from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.models import Tenant, AppUser, Mt5Profile, TenantAuditEvent
from app.services.tenancy import CurrentPrincipal, TenantScope


@pytest.mark.postgres
def test_tenant_isolation_rls(postgres_db):
    """Test that RLS policies isolate tenant data."""
    # Create two tenants
    tenant_a = Tenant(name="Tenant A", slug="tenant-a", owner_id="owner-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b", owner_id="owner-b")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    # Create users for each tenant
    user_a = AppUser(tenant_id=tenant_a.id, email="a@example.com", display_name="User A", role="OWNER", owner_id="owner-a")
    user_b = AppUser(tenant_id=tenant_b.id, email="b@example.com", display_name="User B", role="OWNER", owner_id="owner-b")
    postgres_db.add_all([user_a, user_b])
    postgres_db.commit()

    # Create MT5 profiles for each tenant
    profile_a = Mt5Profile(
        tenant_id=tenant_a.id,
        label="Profile A",
        server="Server-A",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD", "GBPUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
    )
    profile_b = Mt5Profile(
        tenant_id=tenant_b.id,
        label="Profile B",
        server="Server-B",
        login=67890,
        primary_symbol="USDJPY",
        symbols=["USDJPY"],
        volume_lots=0.2,
        password_encrypted=b"encrypted",
    )
    postgres_db.add_all([profile_a, profile_b])
    postgres_db.commit()

    # Test RLS: Session scoped to tenant_a should only see tenant_a's profiles
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_a.id)})
    results_a = postgres_db.execute(select(Mt5Profile)).scalars().all()
    assert len(results_a) == 1
    assert results_a[0].tenant_id == tenant_a.id
    assert results_a[0].label == "Profile A"

    # Test RLS: Session scoped to tenant_b should only see tenant_b's profiles
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_b.id)})
    results_b = postgres_db.execute(select(Mt5Profile)).scalars().all()
    assert len(results_b) == 1
    assert results_b[0].tenant_id == tenant_b.id
    assert results_b[0].label == "Profile B"

    # Test RLS: Without tenant context, should see no profiles (RLS deny)
    postgres_db.execute(text("RESET app.current_tenant_id"))
    results_none = postgres_db.execute(select(Mt5Profile)).scalars().all()
    assert len(results_none) == 0


@pytest.mark.postgres
def test_tenant_audit_rls(postgres_db):
    """Test that audit events are isolated by tenant."""
    tenant_a = Tenant(name="Tenant A", slug="tenant-a", owner_id="owner-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b", owner_id="owner-b")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    # Create audit events for each tenant
    audit_a = TenantAuditEvent(
        tenant_id=tenant_a.id,
        action="PROFILE_CREATED",
        resource_type="MT5_PROFILE",
        resource_id="1",
        result="SUCCESS",
        actor="user-a",
    )
    audit_b = TenantAuditEvent(
        tenant_id=tenant_b.id,
        action="PROFILE_DELETED",
        resource_type="MT5_PROFILE",
        resource_id="2",
        result="SUCCESS",
        actor="user-b",
    )
    postgres_db.add_all([audit_a, audit_b])
    postgres_db.commit()

    # Test RLS isolation
    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_a.id)})
    audits_a = postgres_db.execute(select(TenantAuditEvent)).scalars().all()
    assert len(audits_a) == 1
    assert audits_a[0].tenant_id == tenant_a.id

    postgres_db.execute(text("SET LOCAL app.current_tenant_id = :tenant_id"), {"tenant_id": str(tenant_b.id)})
    audits_b = postgres_db.execute(select(TenantAuditEvent)).scalars().all()
    assert len(audits_b) == 1
    assert audits_b[0].tenant_id == tenant_b.id


@pytest.mark.postgres
def test_current_principal_scope_enforcement(postgres_db):
    """Test that CurrentPrincipal scope is properly enforced at database level."""
    tenant_a = Tenant(name="Tenant A", slug="tenant-a", owner_id="owner-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b", owner_id="owner-b")
    postgres_db.add_all([tenant_a, tenant_b])
    postgres_db.commit()

    principal_a = CurrentPrincipal(
        user_id=1,
        user_public_id="user-a",
        tenant_id=str(tenant_a.id),
        role="OWNER",
        session_id=1,
        email="a@example.com",
        display_name="User A",
    )

    principal_b = CurrentPrincipal(
        user_id=2,
        user_public_id="user-b",
        tenant_id=str(tenant_b.id),
        role="OWNER",
        session_id=2,
        email="b@example.com",
        display_name="User B",
    )

    # Test scope matching
    scope_a = principal_a.scope
    scope_b = principal_b.scope

    assert scope_a.tenant_id == str(tenant_a.id)
    assert scope_b.tenant_id == str(tenant_b.id)
    assert scope_a != scope_b

    # Verify tenant isolation at application level
    from app.services.tenancy import set_database_tenant
    from app.models import Mt5Profile

    profile_a = Mt5Profile(
        tenant_id=tenant_a.id,
        label="Profile A",
        server="Server-A",
        login=12345,
        primary_symbol="EURUSD",
        symbols=["EURUSD"],
        volume_lots=0.1,
        password_encrypted=b"encrypted",
    )
    profile_b = Mt5Profile(
        tenant_id=tenant_b.id,
        label="Profile B",
        server="Server-B",
        login=67890,
        primary_symbol="USDJPY",
        symbols=["USDJPY"],
        volume_lots=0.2,
        password_encrypted=b"encrypted",
    )
    postgres_db.add_all([profile_a, profile_b])
    postgres_db.commit()

    # Set database tenant context to tenant_a
    set_database_tenant(postgres_db, scope_a, profile_a.id)
    results = postgres_db.execute(select(Mt5Profile)).scalars().all()
    assert len(results) == 1
    assert results[0].tenant_id == tenant_a.id

    # Set database tenant context to tenant_b
    set_database_tenant(postgres_db, scope_b, profile_b.id)
    results = postgres_db.execute(select(Mt5Profile)).scalars().all()
    assert len(results) == 1
    assert results[0].tenant_id == tenant_b.id