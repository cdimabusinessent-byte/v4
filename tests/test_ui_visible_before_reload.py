"""Buttons that reload must keep the success line visible first."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

PASSWORD = "correct-horse-battery-staple"


def make_client() -> tuple[TestClient, Session, dict[str, str]]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    auth = MobileAuthService()
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email="owner@example.com", password=PASSWORD, display_name="owner", device_name="test"
        ),
    )
    result = auth.login_user(
        db, MobileAuthLoginRequest(email="owner@example.com", password=PASSWORD)
    )
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    user = db.scalar(select(AppUser).where(AppUser.email == "owner@example.com"))
    assert user is not None
    return client, db, {"Authorization": f"Bearer {result['session']['token']}"}


def test_billing_trial_keeps_success_visible_before_reload():
    client, _db, _headers = make_client()
    script = client.get("/static/js/billing.js").text
    assert script.count("reloadAfterMessage()") == 1
    assert script.count("window.setTimeout(() => window.location.reload(), 3000)") == 1
    assert "600" not in script
    assert "scrollIntoView" in script
    trial = script.split("[data-billing-trial]", 1)[1]
    assert "reloadAfterMessage()" in trial
    assert 'say("The request was accepted.")' in script


def test_members_actions_keep_success_visible_before_reload():
    client, _db, _headers = make_client()
    script = client.get("/static/js/members.js").text
    assert script.count("reloadAfterMessage()") == 1
    assert script.count("window.setTimeout(() => window.location.reload(), 3000)") == 1
    assert "500" not in script
    assert "scrollIntoView" in script
    assert 'say("Done.")' in script
    # Invite creation with a link must not reload. The link is shown once.
    assert "if (answer && answer.invite_url)" in script


def test_workspace_switch_keeps_success_visible_before_reload():
    client, _db, _headers = make_client()
    script = client.get("/static/js/workspace-picker.js").text
    assert script.count("reloadAfterMessage(show(") == 1
    assert script.count("window.setTimeout(() => window.location.reload(), 3000)") == 1
    assert "window.location.reload();" not in script
    assert "scrollIntoView" in script
    assert "Switched to" in script


def test_navigation_actions_are_not_delayed():
    client, _db, _headers = make_client()
    login = client.get("/static/js/login.js").text
    shell = client.get("/static/js/shell.js").text
    reauth = client.get("/static/js/reauth.js").text
    billing = client.get("/static/js/billing.js").text
    # Sign-in, sign-out, re-sign-in, and leaving for the payment page go
    # at once. No success line is read before they leave.
    assert 'window.location.assign("/")' in login
    assert 'window.location.assign("/login")' in shell
    assert "window.location.assign(back)" in reauth
    assert "window.location.assign(answer.url)" in billing
    assert "reloadAfterMessage" not in login
    assert "reloadAfterMessage" not in shell
    assert "reloadAfterMessage" not in reauth
