"""API tests for advanced trader risk overrides."""

from __future__ import annotations

from fastapi import Request
from fastapi.testclient import TestClient

from app.api.dependencies import require_csrf, require_current_principal
from app.config import get_settings
from app.database import get_db
from app.main import app as shared_app
from app.models import Mt5Profile, Tenant, TenantEntitlement
from app.services.tenancy import CurrentPrincipal, TenantScope

TENANT_ID = "risk-api"
OTHER_TENANT_ID = "risk-api-other"


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models import Base
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def _fixture():
    db, factory = _db()
    db.add(Tenant(id=TENANT_ID, name="Risk API", status="ACTIVE"))
    db.add(Tenant(id=OTHER_TENANT_ID, name="Other Risk API", status="ACTIVE"))
    db.commit()

    def _ent(tenant_id, plan_code="TRADER", status="ACTIVE"):
        row = TenantEntitlement(tenant_id=tenant_id)
        db.add(row)
        row.plan_code = plan_code
        row.status = status
        row.live_execution_allowed = True
        row.features_json = "[]"
        db.commit()

    _ent(TENANT_ID)
    _ent(OTHER_TENANT_ID)

    profile = Mt5Profile(
        tenant_id=TENANT_ID,
        owner_id=TENANT_ID,
        label="Risk profile",
        login=1,
        password_encrypted="x",
        server="D",
        verified_trade_mode=0,
        verified_login=1,
        verified_server="D",
        last_connection_ok=True,
    )
    db.add(profile)
    db.commit()
    return db, profile


def _overrides(db, tenant_id=TENANT_ID):
    principal = CurrentPrincipal(
        user_id=1,
        user_public_id="risk-user",
        tenant_id=tenant_id,
        role="OWNER",
        session_id=1,
        email="risk@example.com",
        display_name="Risk User",
    )

    def principal_dependency(http_request: Request):
        http_request.state.principal = principal
        return principal

    shared_app.dependency_overrides[get_db] = lambda: db
    shared_app.dependency_overrides[require_current_principal] = principal_dependency
    shared_app.dependency_overrides[require_csrf] = principal_dependency


def _cleanup():
    shared_app.dependency_overrides.pop(get_db, None)
    shared_app.dependency_overrides.pop(require_current_principal, None)
    shared_app.dependency_overrides.pop(require_csrf, None)


def test_risk_override_api_round_trip():
    db, profile = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            put = client.put(
                f"/api/risk-overrides/{profile.id}",
                json={"overrides": {"risk_daily_loss_limit_pct": 1.5}, "updated_by": "tester"},
            )
            assert put.status_code == 200, put.text
            assert put.json()["override"]["risk_daily_loss_limit_pct"] == 1.5

            get = client.get(f"/api/risk-overrides/{profile.id}")
            assert get.status_code == 200, get.text
            assert get.json()["override"]["risk_daily_loss_limit_pct"] == 1.5

            delete = client.delete(f"/api/risk-overrides/{profile.id}")
            assert delete.status_code == 200, delete.text

            get2 = client.get(f"/api/risk-overrides/{profile.id}")
            assert get2.status_code == 200
            assert get2.json()["override"] is None
    finally:
        _cleanup()
        db.close()


def test_risk_override_api_rejects_free_plan():
    db, profile = _fixture()
    ent = db.query(TenantEntitlement).filter_by(tenant_id=TENANT_ID).first() if False else None
    from app.models import TenantEntitlement

    row = db.get(TenantEntitlement, TENANT_ID)
    row.plan_code = "PAPER"
    db.commit()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            response = client.put(
                f"/api/risk-overrides/{profile.id}",
                json={"overrides": {"risk_daily_loss_limit_pct": 1.0}},
            )
            assert response.status_code == 402, response.text
    finally:
        _cleanup()
        db.close()


def test_risk_override_api_rejects_cross_tenant():
    db, profile = _fixture()
    _overrides(db, OTHER_TENANT_ID)
    try:
        with TestClient(shared_app) as client:
            response = client.get(f"/api/risk-overrides/{profile.id}")
            assert response.status_code == 404, response.text
    finally:
        _cleanup()
        db.close()


def test_risk_override_api_rejects_bad_value():
    db, profile = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            response = client.put(
                f"/api/risk-overrides/{profile.id}",
                json={"overrides": {"risk_daily_loss_limit_pct": -1}},
            )
            assert response.status_code == 400, response.text
    finally:
        _cleanup()
        db.close()


def test_risk_override_api_clears_individual_field():
    db, profile = _fixture()
    _overrides(db)
    try:
        with TestClient(shared_app) as client:
            client.put(
                f"/api/risk-overrides/{profile.id}",
                json={"overrides": {"risk_daily_loss_limit_pct": 1.5}},
            )
            cleared = client.put(
                f"/api/risk-overrides/{profile.id}",
                json={"overrides": {"risk_daily_loss_limit_pct": None}},
            )
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["override"]["risk_daily_loss_limit_pct"] is None
    finally:
        _cleanup()
        db.close()
