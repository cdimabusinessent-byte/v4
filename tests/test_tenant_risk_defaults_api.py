"""API tests for tenant-level risk defaults."""

from __future__ import annotations

from fastapi import Request
from fastapi.testclient import TestClient

from app.api.dependencies import require_csrf, require_current_principal
from app.database import get_db
from app.main import app as shared_app
from app.models import Tenant, TenantEntitlement
from app.services.tenancy import CurrentPrincipal

TENANT_ID = "tenant-defaults"


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models import Base

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _fixture():
    db, factory = _db()
    db.add(Tenant(id=TENANT_ID, name="Tenant Defaults", status="ACTIVE"))
    db.commit()

    row = TenantEntitlement(tenant_id=TENANT_ID)
    db.add(row)
    row.plan_code = "TRADER"
    row.status = "ACTIVE"
    row.live_execution_allowed = True
    row.features_json = "[]"
    db.commit()
    return db


def _overrides(db, plan_code="TRADER"):
    principal = CurrentPrincipal(
        user_id=1,
        user_public_id="td-user",
        tenant_id=TENANT_ID,
        role="OWNER",
        session_id=1,
        email="td@example.com",
        display_name="TD User",
    )

    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    shared_app.dependency_overrides[get_db] = lambda: db
    shared_app.dependency_overrides[require_current_principal] = principal_dependency
    shared_app.dependency_overrides[require_csrf] = principal_dependency

    from app.models import TenantEntitlement

    ent = db.get(TenantEntitlement, TENANT_ID)
    ent.plan_code = plan_code
    db.commit()


def _cleanup():
    shared_app.dependency_overrides.pop(get_db, None)
    shared_app.dependency_overrides.pop(require_current_principal, None)
    shared_app.dependency_overrides.pop(require_csrf, None)


def test_tenant_risk_defaults_round_trip():
    db = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            put = client.put(
                "/api/tenant-risk-defaults",
                json={"overrides": {"risk_daily_loss_limit_pct": 2.0}, "updated_by": "tester"},
            )
            assert put.status_code == 200, put.text
            assert put.json()["override"]["risk_daily_loss_limit_pct"] == 2.0

            get = client.get("/api/tenant-risk-defaults")
            assert get.status_code == 200, get.text
            assert get.json()["override"]["risk_daily_loss_limit_pct"] == 2.0

            delete = client.delete("/api/tenant-risk-defaults")
            assert delete.status_code == 200, delete.text

            get2 = client.get("/api/tenant-risk-defaults")
            assert get2.status_code == 200
            assert get2.json()["override"] is None
    finally:
        _cleanup()
        db.close()


def test_tenant_risk_defaults_rejects_free_plan():
    db = _fixture()
    _overrides(db, "PAPER")
    try:
        with TestClient(shared_app) as client:
            response = client.put(
                "/api/tenant-risk-defaults",
                json={"overrides": {"risk_daily_loss_limit_pct": 1.0}},
            )
            assert response.status_code == 402, response.text
    finally:
        _cleanup()
        db.close()


def test_tenant_risk_defaults_rejects_bad_value():
    db = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            response = client.put(
                "/api/tenant-risk-defaults",
                json={"overrides": {"risk_daily_loss_limit_pct": -1}},
            )
            assert response.status_code == 400, response.text
    finally:
        _cleanup()
        db.close()


def test_tenant_risk_defaults_clears_field():
    db = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            client.put(
                "/api/tenant-risk-defaults",
                json={"overrides": {"risk_daily_loss_limit_pct": 2.0}},
            )
            cleared = client.put(
                "/api/tenant-risk-defaults",
                json={"overrides": {"risk_daily_loss_limit_pct": None}},
            )
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["override"]["risk_daily_loss_limit_pct"] is None
    finally:
        _cleanup()
        db.close()