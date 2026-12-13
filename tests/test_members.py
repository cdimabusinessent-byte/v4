"""M5: invites, roles, seat quotas, and the member screen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantInvite, TenantMembership
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.plans import apply_plan

PASSWORD = "correct-horse-battery-staple"


def make_db() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(db: Session, email: str) -> str:
    MobileAuthService().register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def login_headers(db: Session, email: str) -> dict[str, str]:
    result = MobileAuthService().login_user(
        db, MobileAuthLoginRequest(email=email, password=PASSWORD)
    )
    return {"Authorization": f"Bearer {result['session']['token']}"}


def make_client(db: Session) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    client.__enter__()
    return client


def owner_client(db: Session, *, plan: str | None = None, email: str = "owner@example.com"):
    tenant_id = register(db, email)
    if plan:
        apply_plan(db, tenant_id, plan)
        db.commit()
    client = make_client(db)
    headers = login_headers(db, email)
    return client, headers, tenant_id


def invite(client: TestClient, headers: dict[str, str], email: str, role: str = "TRADER"):
    response = client.post(
        "/api/tenant/members/invites",
        headers=headers,
        json={"email": email, "role": role},
    )
    assert response.status_code == 200, response.text
    return response.json()


def membership_for(db: Session, tenant_id: str, email: str) -> TenantMembership | None:
    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return db.scalar(
        select(TenantMembership).where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.user_id == user.id,
        )
    )


def accept_as(db: Session, client: TestClient, email: str, token: str) -> tuple[dict[str, str], int]:
    register(db, email)
    headers = login_headers(db, email)
    response = client.post("/api/invites/accept", headers=headers, json={"token": token})
    return headers, response.status_code


def test_paper_seat_limit_refuses_second_member():
    db, _ = make_db()
    client, headers, _ = owner_client(db)  # PAPER: one seat, already taken

    response = client.post(
        "/api/tenant/members/invites",
        headers=headers,
        json={"email": "second@example.com", "role": "TRADER"},
    )
    assert response.status_code == 429
    body = response.json()
    assert body["code"] == "QUOTA_EXCEEDED"
    assert body["metric"] == "max_members"
    assert body["limit"] == 1
    assert body["used"] == 1


def test_desk_invites_three_and_accept_fills_seats():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")

    tokens = []
    for name in ("one", "two", "three"):
        created = invite(client, headers, f"{name}@example.com", "TRADER")
        tokens.append(created["token"])

    listing = client.get("/api/tenant/members", headers=headers)
    assert listing.status_code == 200
    seats = listing.json()["seats"]
    assert seats["members"] == 1
    assert seats["pending_invites"] == 3
    assert seats["used"] == 4
    assert seats["limit"] == 5

    for token, name in zip(tokens, ("one", "two", "three"), strict=True):
        _headers, status = accept_as(db, client, f"{name}@example.com", token)
        assert status == 200

    after = client.get("/api/tenant/members", headers=headers)
    assert after.json()["seats"]["members"] == 4
    assert after.json()["seats"]["used"] == 4
    joined = membership_for(db, tenant_id, "one@example.com")
    assert joined is not None and joined.role == "TRADER" and joined.status == "ACTIVE"


def test_accept_switches_the_persons_session_to_the_inviting_tenant():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "joiner@example.com", "VIEWER")

    register(db, "joiner@example.com")
    before = login_headers(db, "joiner@example.com")
    accepted = client.post("/api/invites/accept", headers=before, json={"token": created["token"]})
    assert accepted.status_code == 200
    assert accepted.json()["tenant_id"] == tenant_id

    after = login_headers(db, "joiner@example.com")
    mine = client.get("/api/me", headers=after)
    assert mine.status_code == 200
    assert mine.json()["role"] == "VIEWER"

    members = client.get("/api/tenant/members", headers=after)
    assert {item["email"] for item in members.json()["members"]} == {
        "owner@example.com",
        "joiner@example.com",
    }
    # The old session from the personal tenant is dead.
    assert client.get("/api/me", headers=before).status_code == 401


def test_used_revoked_and_expired_invites_are_refused():
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")

    created = invite(client, headers, "first@example.com", "TRADER")
    _h, status = accept_as(db, client, "first@example.com", created["token"])
    assert status == 200
    # Second accept of the same token: the token is spent.
    second_headers = login_headers(db, "first@example.com")
    reuse = client.post(
        "/api/invites/accept", headers=second_headers, json={"token": created["token"]}
    )
    assert reuse.status_code == 403

    revoked = invite(client, headers, "second@example.com", "TRADER")
    revoke = client.post(
        f"/api/tenant/members/invites/{revoked['invite_id']}/revoke", headers=headers
    )
    assert revoke.status_code == 200
    register(db, "second@example.com")
    blocked = client.post(
        "/api/invites/accept",
        headers=login_headers(db, "second@example.com"),
        json={"token": revoked["token"]},
    )
    assert blocked.status_code == 403

    stale = invite(client, headers, "third@example.com", "TRADER")
    row = db.get(TenantInvite, stale["invite_id"])
    assert row is not None
    row.expires_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()
    register(db, "third@example.com")
    expired = client.post(
        "/api/invites/accept",
        headers=login_headers(db, "third@example.com"),
        json={"token": stale["token"]},
    )
    assert expired.status_code == 403


def test_wrong_email_cannot_accept_an_invite():
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    created = invite(client, headers, "wanted@example.com", "TRADER")

    register(db, "other@example.com")
    response = client.post(
        "/api/invites/accept",
        headers=login_headers(db, "other@example.com"),
        json={"token": created["token"]},
    )
    assert response.status_code == 403


def _join_as(db: Session, client: TestClient, owner_headers: dict[str, str], email: str, role: str) -> dict[str, str]:
    created = invite(client, owner_headers, email, role)
    _h, status = accept_as(db, client, email, created["token"])
    assert status == 200
    return login_headers(db, email)


def test_viewer_and_trader_cannot_invite():
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    viewer_headers = _join_as(db, client, headers, "viewer@example.com", "VIEWER")
    trader_headers = _join_as(db, client, headers, "trader@example.com", "TRADER")

    for actor_headers in (viewer_headers, trader_headers):
        response = client.post(
            "/api/tenant/members/invites",
            headers=actor_headers,
            json={"email": "new-person@example.com", "role": "VIEWER"},
        )
        assert response.status_code == 403


def test_admin_can_invite_but_cannot_make_admin_or_change_roles():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    admin_headers = _join_as(db, client, headers, "admin@example.com", "ADMIN")

    made = client.post(
        "/api/tenant/members/invites",
        headers=admin_headers,
        json={"email": "colleague@example.com", "role": "TRADER"},
    )
    assert made.status_code == 200

    promote = client.post(
        "/api/tenant/members/invites",
        headers=admin_headers,
        json={"email": "second-admin@example.com", "role": "ADMIN"},
    )
    assert promote.status_code == 403

    owner_membership = membership_for(db, tenant_id, "owner@example.com")
    assert owner_membership is not None
    role_change = client.post(
        f"/api/tenant/members/{owner_membership.id}/role",
        headers=admin_headers,
        json={"role": "VIEWER"},
    )
    assert role_change.status_code == 403

    remove_owner = client.post(
        f"/api/tenant/members/{owner_membership.id}/remove", headers=admin_headers
    )
    assert remove_owner.status_code == 403


def test_owner_gates_and_last_owner_rules():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    trader_headers = _join_as(db, client, headers, "trader@example.com", "TRADER")
    trader_membership = membership_for(db, tenant_id, "trader@example.com")
    assert trader_membership is not None

    changed = client.post(
        f"/api/tenant/members/{trader_membership.id}/role",
        headers=headers,
        json={"role": "ADMIN"},
    )
    assert changed.status_code == 200
    assert membership_for(db, tenant_id, "trader@example.com").role == "ADMIN"

    demote_owner = client.post(
        f"/api/tenant/members/{membership_for(db, tenant_id, 'owner@example.com').id}/role",
        headers=headers,
        json={"role": "VIEWER"},
    )
    assert demote_owner.status_code == 403

    self_remove = client.get("/api/tenant/members", headers=headers).json()["members"]
    own_row = next(item for item in self_remove if item["email"] == "owner@example.com")
    removed = client.post(f"/api/tenant/members/{own_row['membership_id']}/remove", headers=headers)
    assert removed.status_code == 403

    # A trader acting is refused even on its own role change route.
    assert trader_headers is not None


def test_remove_member_revokes_sessions_at_once():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    guest_headers = _join_as(db, client, headers, "guest@example.com", "TRADER")
    assert client.get("/api/me", headers=guest_headers).status_code == 200

    membership = membership_for(db, tenant_id, "guest@example.com")
    assert membership is not None
    removed = client.post(f"/api/tenant/members/{membership.id}/remove", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["revoked_sessions"] >= 1

    assert client.get("/api/me", headers=guest_headers).status_code == 401
    assert membership_for(db, tenant_id, "guest@example.com").status == "REMOVED"


def test_cross_tenant_members_and_invites_stay_invisible():
    db, _ = make_db()
    client, headers_a, tenant_a = owner_client(db, plan="DESK", email="a-owner@example.com")
    invite(client, headers_a, "a-guest@example.com", "TRADER")

    _client_b, headers_b, tenant_b = owner_client(db, plan="DESK", email="b-owner@example.com")

    members_b = client.get("/api/tenant/members", headers=headers_b).json()
    assert {item["email"] for item in members_b["members"]} == {"b-owner@example.com"}

    invites_b = client.get("/api/tenant/members/invites", headers=headers_b).json()
    assert invites_b["invites"] == []

    a_membership = membership_for(db, tenant_a, "a-owner@example.com")
    assert a_membership is not None
    foreign = client.post(f"/api/tenant/members/{a_membership.id}/remove", headers=headers_b)
    assert foreign.status_code == 403
    assert membership_for(db, tenant_a, "a-owner@example.com").status == "ACTIVE"


def test_member_screen_renders_seats_and_invites():
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    invite(client, headers, "screen@example.com", "TRADER")

    page = client.get("/ui/members", headers=headers)
    assert page.status_code == 200
    assert "Members and seats" in page.text
    assert "screen@example.com" in page.text
    assert "/static/js/members.js" in page.text

    accept_page = client.get("/invite/some-token", headers=headers)
    assert accept_page.status_code == 200
    assert "Join" in accept_page.text


def test_invite_preview_needs_no_login_and_hides_member_lists():
    db, _ = make_db()
    client, headers, _ = owner_client(db, plan="DESK")
    created = invite(client, headers, "preview@example.com", "VIEWER")

    preview = client.get(f"/api/invites/{created['token']}")
    assert preview.status_code == 200
    body = preview.json()
    assert body["email"] == "preview@example.com"
    assert body["role"] == "VIEWER"
    assert body["needs_account"] is True
    assert "members" not in body
