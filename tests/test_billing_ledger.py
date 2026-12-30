"""Focused tests for credit ledger and plan comparison hints."""

from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, CreditTransaction
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.credits import consume_credits, cost_for

PASSWORD = "correct-horse-battery-staple"


def make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db, email):
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email, password=PASSWORD, display_name=email.split("@")[0], device_name="test"
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db, email):
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def test_credit_ledger_api_returns_tenant_transactions():
    db, _ = make_db()
    tenant_id = register(db, "owner@example.com")
    from app.services.tenancy import TenantScope

    scope = TenantScope(tenant_id=tenant_id)
    cost = cost_for("companion_question")
    consume_credits(db, scope, cost.bucket, cost.cost, "companion_question", ref_id="test-ref")
    db.commit()

    client = make_client(db)
    headers = login_headers(db, "owner@example.com")
    response = client.get("/api/billing/credits/ledger", headers=headers)
    assert response.status_code == 200, response.text
    rows = response.json()["transactions"]
    assert any(r["reason"] == "companion_question" and r["bucket"] == "companion" for r in rows)
    assert all(r["bucket"] in {"trading", "companion", "learning", "research"} for r in rows)
    assert rows[0]["amount"] == -1
    assert rows[0]["reason"] == "companion_question"


def test_billing_page_renders_comparison_and_cost_hints():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")
    page = client.get("/ui/billing", headers=headers)
    assert page.status_code == 200, page.text[:500]
    assert "Plan comparison" in page.text
    assert "Credit cost hints" in page.text
    assert "Credit ledger" in page.text


def test_annual_plans_are_offered_in_billing_but_not_public_plans():
    from app.services.plans import billing_plan_payload, public_plan_payload

    public_names = [p["name"] for p in public_plan_payload()]
    billing_names = [p["name"] for p in billing_plan_payload()]
    assert "Trader Annual" not in public_names
    assert "Trader Annual" in billing_names
    annual = next(p for p in billing_plan_payload() if p["code"] == "TRADER_ANNUAL")
    assert annual["interval"] == "YEAR"


def test_billing_js_has_no_browser_dialogs():
    root = pathlib.Path(__file__).resolve().parent.parent
    script = (root / "app" / "static" / "js" / "billing.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script
    assert "prompt(" not in script and "alert(" not in script
