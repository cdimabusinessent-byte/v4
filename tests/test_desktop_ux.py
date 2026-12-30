"""Focused checks for desktop slide-over ticket and saved layout presets."""

from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService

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


def test_command_center_renders_ticket_and_layout_presets():
    db, _ = make_db()
    register(db, "owner@example.com")
    client = make_client(db)
    headers = login_headers(db, "owner@example.com")

    page = client.get("/ui/command-center", headers=headers)
    assert page.status_code == 200, page.text[:500]
    assert "ticket-drawer" in page.text
    assert "layout-preset-save" in page.text
    assert "data-ticket-open" in page.text


def test_desktop_ux_js_has_no_browser_dialogs():
    root = pathlib.Path(__file__).resolve().parent.parent
    script = (root / "app" / "static" / "js" / "desktop-ux.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script
    assert "prompt(" not in script and "alert(" not in script
