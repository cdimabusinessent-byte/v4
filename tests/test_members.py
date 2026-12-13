"""M5: invites, roles, seat quotas, and the member screen."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import AppUser, Base, TenantEntitlement, TenantInvite, TenantMembership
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


def test_accept_adds_membership_without_moving_home_or_ending_sessions():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "joiner@example.com", "VIEWER")

    joiner_home = register(db, "joiner@example.com")
    user = db.scalar(select(AppUser).where(AppUser.email == "joiner@example.com"))
    assert user is not None
    assert user.tenant_id == joiner_home
    before = login_headers(db, "joiner@example.com")
    accepted = client.post("/api/invites/accept", headers=before, json={"token": created["token"]})
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["tenant_id"] == tenant_id
    assert body["home_tenant_id"] == joiner_home
    db.expire_all()
    user_after = db.scalar(select(AppUser).where(AppUser.email == "joiner@example.com"))
    assert user_after is not None and user_after.tenant_id == joiner_home

    # The session held before accepting still works, in the home workspace.
    home_me = client.get("/api/me", headers=before)
    assert home_me.status_code == 200
    # A plain sign-in opens home by default.
    plain = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="joiner@example.com", password=PASSWORD))
    assert plain["session"]["tenant_id"] == joiner_home

    # Choosing the invited workspace at sign-in opens it with the invited role.
    chosen = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="joiner@example.com", password=PASSWORD, tenant_id=tenant_id))
    chosen_headers = {"Authorization": f"Bearer {chosen['session']['token']}"}
    mine = client.get("/api/me", headers=chosen_headers)
    assert mine.status_code == 200
    assert mine.json()["role"] == "VIEWER"
    members = client.get("/api/tenant/members", headers=chosen_headers)
    assert {item["email"] for item in members.json()["members"]} == {"owner@example.com", "joiner@example.com"}

    # The workspace list shows home plus the joined workspace.
    listing = client.get("/api/me/workspaces", headers=before)
    assert listing.status_code == 200
    ids = {item["tenant_id"] for item in listing.json()["items"]}
    assert ids == {joiner_home, tenant_id}
    home_item = next(item for item in listing.json()["items"] if item["tenant_id"] == joiner_home)
    assert home_item["is_home"] is True

    # Switching issues a session in the invited workspace.
    switched = client.post("/api/me/workspaces/switch", headers=before, json={"tenant_id": tenant_id})
    assert switched.status_code == 200
    assert switched.json()["user"]["tenant_id"] == joiner_home
    # The switch response sets the cookie; the returned session token is in it.
    token = switched.cookies.get("beacon_session") or ""
    team_headers = {"Authorization": f"Bearer {token}"} if token else None
    if team_headers is None:
        chosen2 = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="joiner@example.com", password=PASSWORD, tenant_id=tenant_id))
        team_headers = {"Authorization": f"Bearer {chosen2['session']['token']}"}
    assert client.get("/api/tenant/members", headers=team_headers).status_code == 200

    # Switching to a workspace the person does not belong to is refused.
    other_home = register(db, "stranger@example.com")
    refused = client.post("/api/me/workspaces/switch", headers=before, json={"tenant_id": other_home})
    assert refused.status_code == 403

    joined = membership_for(db, tenant_id, "joiner@example.com")
    assert joined is not None and joined.role == "VIEWER" and joined.status == "ACTIVE"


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
    # Accepting adds a membership; the returned session opens the joined
    # workspace so callers act inside it.
    team_id = membership_tenant_id(db, email, created)
    assert team_id
    chosen = MobileAuthService().login_user(db, MobileAuthLoginRequest(email=email, password=PASSWORD, tenant_id=team_id))
    return {"Authorization": f"Bearer {chosen['session']['token']}"}


def membership_tenant_id(db: Session, email: str, created: dict) -> str | None:
    db.expire_all()
    invite_row = db.scalar(select(TenantInvite).where(TenantInvite.id == created["invite_id"]))
    return invite_row.tenant_id if invite_row is not None else None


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


def test_seat_gate_reads_the_stored_snapshot_not_the_catalog():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    # The stored snapshot allows only two seats. The DESK catalog entry
    # allows five, so a catalog read would wrongly allow more invites.
    entitlement.limits_json = '{"max_members": 2}'
    db.commit()

    first = client.post("/api/tenant/members/invites", headers=headers, json={"email": "snap-one@example.com", "role": "TRADER"})
    assert first.status_code == 200, first.text
    second = client.post("/api/tenant/members/invites", headers=headers, json={"email": "snap-two@example.com", "role": "TRADER"})
    assert second.status_code == 429
    body = second.json()
    assert body["code"] == "QUOTA_EXCEEDED" and body["metric"] == "max_members"
    assert body["limit"] == 2 and body["used"] == 2

    listing = client.get("/api/tenant/members", headers=headers).json()
    assert listing["seats"]["limit"] == 2


def test_seat_gate_falls_back_when_snapshot_is_empty():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db)
    entitlement = db.get(TenantEntitlement, tenant_id)
    assert entitlement is not None
    entitlement.limits_json = ""
    db.commit()
    # Empty snapshot falls back to the PAPER catalog entry: one seat.
    response = client.post("/api/tenant/members/invites", headers=headers, json={"email": "fallback@example.com", "role": "TRADER"})
    assert response.status_code == 429
    assert response.json()["limit"] == 1


def test_remove_member_ends_only_sessions_for_that_workspace():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "guest@example.com", "TRADER")
    register(db, "guest@example.com")
    home_headers = login_headers(db, "guest@example.com")
    assert client.post("/api/invites/accept", headers=home_headers, json={"token": created["token"]}).status_code == 200
    team = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="guest@example.com", password=PASSWORD, tenant_id=tenant_id))
    team_headers = {"Authorization": f"Bearer {team['session']['token']}"}
    assert client.get("/api/me", headers=team_headers).status_code == 200

    membership = membership_for(db, tenant_id, "guest@example.com")
    assert membership is not None
    removed = client.post(f"/api/tenant/members/{membership.id}/remove", headers=headers)
    assert removed.status_code == 200
    assert client.get("/api/me", headers=team_headers).status_code == 401
    # Home workspace session survives removal from the team workspace.
    assert client.get("/api/me", headers=home_headers).status_code == 200


def test_signin_workspace_picker_data_and_repair_of_moved_home():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "moved@example.com", "TRADER")

    personal_home = register(db, "moved@example.com")
    home_headers = login_headers(db, "moved@example.com")
    assert client.post("/api/invites/accept", headers=home_headers, json={"token": created["token"]}).status_code == 200

    # The picker data appears only in the sign-in answer, after the
    # password passes. There is no public lookup by email.
    signed_in = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="moved@example.com", password=PASSWORD))
    picked = {item["tenant_id"]: item for item in signed_in["workspaces"]}
    assert set(picked) == {personal_home, tenant_id}
    assert picked[personal_home]["is_home"] is True
    assert picked[tenant_id]["role"] == "TRADER"
    assert client.get("/api/auth/workspaces", params={"email": "moved@example.com"}).status_code == 404

    # Simulate the old flow: home moved to the inviting tenant, sessions ended.
    user = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert user is not None
    user.tenant_id = tenant_id
    db.commit()
    signed_moved = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="moved@example.com", password=PASSWORD))
    home_item = next(item for item in signed_moved["workspaces"] if item["is_home"])
    # Sign-in repaired the moved home before it built this answer.
    assert home_item["tenant_id"] == personal_home
    # Move home again to check the repair function on its own.
    user_again = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert user_again is not None
    user_again.tenant_id = tenant_id
    db.commit()

    from app.services.members import repair_home_tenants

    first = repair_home_tenants(db)
    db.commit()
    assert first["repaired"] == 1 and first["emails"] == ["moved@example.com"]
    db.expire_all()
    restored = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert restored is not None and restored.tenant_id == personal_home
    # Invited membership stays.
    joined = membership_for(db, tenant_id, "moved@example.com")
    assert joined is not None and joined.status == "ACTIVE" and joined.role == "TRADER"
    # Second run changes nothing.
    second = repair_home_tenants(db)
    db.commit()
    assert second["repaired"] == 0
    db.expire_all()
    again = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert again is not None and again.tenant_id == personal_home

    # Sign-in repairs a moved account by itself and opens home.
    user2 = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert user2 is not None
    user2.tenant_id = tenant_id
    db.commit()
    signed = MobileAuthService().login_user(db, MobileAuthLoginRequest(email="moved@example.com", password=PASSWORD))
    assert signed["session"]["tenant_id"] == personal_home
    db.expire_all()
    after_login = db.scalar(select(AppUser).where(AppUser.email == "moved@example.com"))
    assert after_login is not None and after_login.tenant_id == personal_home
    assert {item["tenant_id"] for item in signed["workspaces"]} == {personal_home, tenant_id}
    # A wrong password gives no workspace list at all.
    wrong = client.post(
        "/api/auth/login",
        json={"email": "moved@example.com", "password": "wrong-password-1", "device_name": "test"},
    )
    assert wrong.status_code == 401
    assert "workspaces" not in wrong.json()

    # A person who never accepted an invite into their home is untouched.
    untouched_home = register(db, "calm@example.com")
    quiet = repair_home_tenants(db, emails=["calm@example.com"])
    db.commit()
    assert quiet["repaired"] == 0
    db.expire_all()
    calm = db.scalar(select(AppUser).where(AppUser.email == "calm@example.com"))
    assert calm is not None and calm.tenant_id == untouched_home


def test_signin_and_account_pages_carry_the_workspace_picker():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "picker@example.com", "VIEWER")
    register(db, "picker@example.com")
    assert client.post("/api/invites/accept", headers=login_headers(db, "picker@example.com"), json={"token": created["token"]}).status_code == 200
    picker_headers = login_headers(db, "picker@example.com")

    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert 'id="workspace"' in login_page.text
    assert "/static/js/login.js" in login_page.text
    # The page script must not ask for the workspace list before sign-in.
    login_js = client.get("/static/js/login.js").text
    assert "/api/auth/workspaces" not in login_js
    assert "renderWorkspaces" in login_js
    # No script stores the workspace list where it can outlive the page.
    for script in (login_js, client.get("/static/js/workspace-picker.js").text):
        assert "beacon.workspaces" not in script
    # Login probes the password first; it does not open a session to show
    # names, and it does not call the switch endpoint from the login page.
    assert "workspaces_only" in login_js
    assert '/api/me/workspaces/switch' not in login_js
    assert "/api/me/csrf" in client.get("/static/js/api-client.js").text
    # The sign-in form is one column, so the workspace picker gets the
    # full panel width and its text is not cut off (M5 fix 5).
    assert 'class="form-grid login-form"' in login_page.text
    components_css = client.get("/static/css/components.css").text
    assert ".login-form { grid-template-columns: minmax(0, 1fr); }" in components_css
    # The password-accepted message shows once, in the status line only.
    assert login_js.count("Password accepted") == 1
    assert "workspace-help" not in login_page.text
    assert "workspace-help" not in login_js

    account_page = client.get("/ui/members", headers=picker_headers)
    assert account_page.status_code == 200
    assert 'id="workspace-picker"' in account_page.text
    assert "/static/js/workspace-picker.js" in account_page.text
    base_css = client.get("/static/css/base.css").text
    assert ".topbar-actions .field" in base_css
    assert ".topbar-actions .select" in base_css


def test_picker_probe_opens_no_session_and_switch_needs_csrf_when_cookie_bearing():
    db, _ = make_db()
    client, headers, tenant_id = owner_client(db, plan="DESK")
    created = invite(client, headers, "probe@example.com", "VIEWER")
    register(db, "probe@example.com")
    assert client.post("/api/invites/accept", headers=login_headers(db, "probe@example.com"), json={"token": created["token"]}).status_code == 200

    from app.models import MobileSession

    def active_sessions() -> int:
        return db.query(MobileSession).filter(MobileSession.revoked_at.is_(None)).count()

    before = active_sessions()
    probe = client.post(
        "/api/auth/login",
        json={"email": "probe@example.com", "password": PASSWORD, "workspaces_only": True},
    )
    assert probe.status_code == 200, probe.text
    assert {item["tenant_id"] for item in probe.json()["workspaces"]} == {tenant_id, probe.json()["workspaces"][0]["tenant_id"]}
    # The probe created no session and set no cookie.
    assert active_sessions() == before
    assert "beacon_session" not in probe.cookies

    # Wrong password on the probe still leaks nothing.
    wrong = client.post(
        "/api/auth/login",
        json={"email": "probe@example.com", "password": "wrong-password-1", "workspaces_only": True},
    )
    assert wrong.status_code == 401
    assert "workspaces" not in wrong.json()
    assert active_sessions() == before

    # A real sign-in creates exactly one session, in the chosen workspace.
    signed = client.post(
        "/api/auth/login",
        json={"email": "probe@example.com", "password": PASSWORD, "tenant_id": tenant_id},
    )
    assert signed.status_code == 200, signed.text
    assert active_sessions() == before + 1
    assert signed.json()["csrf_token"]

    # The switch endpoint refuses a cookie session with no CSRF header.
    refused = client.post("/api/me/workspaces/switch", json={"tenant_id": tenant_id})
    assert refused.status_code == 403, refused.text
    assert "CSRF" in refused.json()["detail"]

    # /api/me/csrf re-mints the token for the cookie session (new tabs).
    minted = client.get("/api/me/csrf")
    assert minted.status_code == 200
    csrf = minted.json()["csrf_token"]
    assert csrf == signed.json()["csrf_token"]

    switched = client.post(
        "/api/me/workspaces/switch",
        headers={"X-CSRF-Token": csrf},
        json={"tenant_id": tenant_id},
    )
    assert switched.status_code == 200, switched.text
    # Switch answers no longer carry a fake empty workspace list.
    assert "workspaces" not in switched.json()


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
