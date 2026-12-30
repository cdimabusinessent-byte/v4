"""API and billing-page checks for referral summary, list and terms."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan
from app.services.referrals import (
    confirm_paid_referral,
    create_referral_code,
)

PASSWORD = "correct-horse-battery-staple"
EMAIL = "referral-owner@example.com"


def _database() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory()


def _signed_in_client(db: Session, email: str = EMAIL) -> tuple[TestClient, AppUser]:
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name="Owner",
            device_name="test",
        ),
    )
    owner = db.scalar(select(AppUser).where(AppUser.email == email))
    assert owner is not None
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    app.state.mobile_auth_service = auth
    signed_in = client.post(
        "/api/auth/login",
        json={"email": email, "password": PASSWORD, "device_name": "Beacon Web"},
    )
    assert signed_in.status_code == 200, signed_in.text
    return client, owner


def test_referral_summary_list_terms_and_billing_ring() -> None:
    db = _database()
    client, owner = _signed_in_client(db)
    try:
        code = create_referral_code(db, owner.tenant_id, owner.id)
        MobileAuthService().register_user(
            db,
            MobileAuthRegisterRequest(
                email="referred-api@example.com",
                password=PASSWORD,
                display_name="Referred",
                device_name="test",
                referral_code=code,
            ),
        )
        referred = db.scalar(select(AppUser).where(AppUser.email == "referred-api@example.com"))
        assert referred is not None
        apply_plan(db, referred.tenant_id, "TRADER", status="ACTIVE", source="PROVIDER")
        db.commit()
        assert confirm_paid_referral(db, referred.tenant_id, invoice_id="inv-api-1") == 100
        MobileAuthService().register_user(
            db,
            MobileAuthRegisterRequest(
                email="pending-api@example.com",
                password=PASSWORD,
                display_name="Pending",
                device_name="test",
                referral_code=code,
            ),
        )

        summary = client.get("/api/referrals/summary")
        assert summary.status_code == 200, summary.text
        payload = summary.json()
        assert payload["code"] == code
        assert payload["link"] == f"/register?ref={code}"
        assert payload["confirmed"] == 1
        assert payload["pending"] == 1
        assert payload["total"] == 2
        assert payload["target"] == 10
        assert payload["left"] == 9
        assert payload["progress_percent"] == 10
        assert payload["reward_percent"] == 10
        assert payload["reward_status"] == "locked"
        assert payload["reward"] is None

        listed = client.get("/api/referrals")
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert len(items) == 2
        assert {item["status"] for item in items} == {"confirmed", "pending"}
        assert all(item["label"].startswith("Referred account #") for item in items)
        assert all("rejected_reason" not in item for item in items)
        assert "referred-api@example.com" not in listed.text
        assert "pending-api@example.com" not in listed.text

        limited = client.get("/api/referrals", params={"limit": 1})
        assert limited.status_code == 200, limited.text
        assert len(limited.json()["items"]) == 1
        assert limited.json()["total"] == 2

        terms = client.get("/api/referrals/terms")
        assert terms.status_code == 200, terms.text
        term_payload = terms.json()
        assert term_payload["target"] == 10
        assert term_payload["reward_percent"] == 10
        assert term_payload["refund_window_days"] == 30
        assert term_payload["reward_expiry_days"] == 365
        assert "30-day refund window" in term_payload["text"]

        page = client.get("/ui/billing")
        assert page.status_code == 200, page.text
        assert "1 / 10" in page.text
        assert "1 of 10 confirmed referrals" in page.text
        assert "9 more confirmed referrals" in page.text
        assert "Referral terms" in page.text
        assert "earn 10% off your next renewal" in page.text
        assert "The 10% renewal reward is planned" not in page.text
    finally:
        client.__exit__(None, None, None)
        db.close()


def test_referral_apis_are_tenant_scoped() -> None:
    db = _database()
    client, owner = _signed_in_client(db)
    try:
        code = create_referral_code(db, owner.tenant_id, owner.id)
        MobileAuthService().register_user(
            db,
            MobileAuthRegisterRequest(
                email="scoped-referred@example.com",
                password=PASSWORD,
                display_name="Referred",
                device_name="test",
                referral_code=code,
            ),
        )
        referred = db.scalar(select(AppUser).where(AppUser.email == "scoped-referred@example.com"))
        assert referred is not None
        apply_plan(db, referred.tenant_id, "TRADER", status="ACTIVE", source="PROVIDER")
        db.commit()
        assert confirm_paid_referral(db, referred.tenant_id, invoice_id="inv-scope-1") == 100

        MobileAuthService().register_user(
            db,
            MobileAuthRegisterRequest(
                email="other-tenant@example.com",
                password=PASSWORD,
                display_name="Other",
                device_name="test",
            ),
        )
        client.cookies.clear()
        signed_in = client.post(
            "/api/auth/login",
            json={"email": "other-tenant@example.com", "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text

        other_summary = client.get("/api/referrals/summary")
        assert other_summary.status_code == 200, other_summary.text
        payload = other_summary.json()
        assert payload["code"] != code
        assert payload["confirmed"] == 0
        assert payload["pending"] == 0
        assert payload["total"] == 0
        assert client.get("/api/referrals").json()["items"] == []
        page = client.get("/ui/billing")
        assert page.status_code == 200, page.text
        assert "scoped-referred@example.com" not in page.text
        assert "0 / 10" in page.text
    finally:
        client.__exit__(None, None, None)
        db.close()
