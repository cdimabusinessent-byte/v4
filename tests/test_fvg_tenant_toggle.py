from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import create_app, get_db
from app.models import Base
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from app.services.tenant_runtime import TenantRuntimeService
from app.services.tenancy import TenantScope


PASSWORD = "correct-horse-battery-staple"


def database() -> tuple[Session, sessionmaker]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(auth: MobileAuthService, db: Session, email: str) -> str:
    auth.register_user(
        db,
        MobileAuthRegisterRequest(
            email=email,
            password=PASSWORD,
            display_name=email.split("@")[0],
            device_name="test",
        ),
    )
    from app.models import AppUser
    from sqlalchemy import select

    user = db.scalar(select(AppUser).where(AppUser.email == email))
    assert user is not None
    return user.tenant_id


def bearer_token(auth: MobileAuthService, db: Session, email: str) -> str:
    result = auth.login_user(
        db,
        MobileAuthLoginRequest(email=email, password=PASSWORD, device_name="test"),
    )
    return result["session"]["token"]


def test_fvg_sell_setup_condition_is_per_tenant() -> None:
    db, _ = database()
    auth = MobileAuthService()
    register(auth, db, "fvg-alice@example.com")
    register(auth, db, "fvg-bob@example.com")
    alice_token = bearer_token(auth, db, "fvg-alice@example.com")
    bob_token = bearer_token(auth, db, "fvg-bob@example.com")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        alice = {"Authorization": f"Bearer {alice_token}"}
        bob = {"Authorization": f"Bearer {bob_token}"}

        assert client.get("/api/fvg-sell-setup/settings", headers=alice).json()["enabled"] is False
        saved = client.post("/api/fvg-sell-setup/settings", headers=alice, json={"enabled": True})
        assert saved.status_code == 200, saved.text
        assert saved.json()["enabled"] is True
        assert client.get("/api/fvg-sell-setup/settings", headers=alice).json()["enabled"] is True

        # Bob keeps the default: one tenant's switch never changes another's.
        assert client.get("/api/fvg-sell-setup/settings", headers=bob).json()["enabled"] is False
    db.close()


def test_fvg_sell_setup_condition_requires_authentication() -> None:
    db, _ = database()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        assert client.get("/api/fvg-sell-setup/settings").status_code == 401
        assert client.post("/api/fvg-sell-setup/settings", json={"enabled": True}).status_code == 401
    db.close()


def test_fvg_sell_setup_condition_post_requires_csrf() -> None:
    db, _ = database()
    auth = MobileAuthService()
    register(auth, db, "fvg-csrf@example.com")

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        signed_in = client.post(
            "/api/auth/login",
            json={"email": "fvg-csrf@example.com", "password": PASSWORD, "device_name": "Beacon Web"},
        )
        assert signed_in.status_code == 200, signed_in.text
        csrf = signed_in.json()["csrf_token"]

        refused = client.post("/api/fvg-sell-setup/settings", json={"enabled": True})
        assert refused.status_code == 403

        allowed = client.post(
            "/api/fvg-sell-setup/settings",
            json={"enabled": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["enabled"] is True
    db.close()


def test_bot_helper_reads_tenant_switch_without_creating_a_row() -> None:
    db, _ = database()
    auth = MobileAuthService()
    tenant_id = register(auth, db, "fvg-bot@example.com")
    service = TenantRuntimeService()
    scope = TenantScope(tenant_id=tenant_id)

    # No runtime row yet: the condition stays off.
    assert service.fvg_sell_setup_enabled_for_tenant(db, tenant_id) is False

    service.set_fvg_sell_setup_enabled(db, scope, True)
    assert service.fvg_sell_setup_enabled_for_tenant(db, tenant_id) is True
    assert service.get_state(db, scope)["fvg_sell_setup_enabled"] is True
    db.close()
