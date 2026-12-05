from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db, get_mt5_profile_service
from app.models import Base
from app.schemas import MobileAuthRegisterRequest, Mt5ProfileCreateRequest
from app.services.auth import MobileAuthService
from app.services.mt5_profiles import Mt5ProfileService
from app.services.mt5_workers import Mt5WorkerLeaseService
from app.services.tenant_runtime import TenantRuntimeService
from app.services.tenancy import TenantScope


def database() -> tuple[Session, sessionmaker]:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(auth: MobileAuthService, db: Session, email: str) -> dict:
    return auth.register_user(db, MobileAuthRegisterRequest(email=email, password="correct-horse-battery-staple", display_name=email.split("@")[0], device_name="test"))


def profile_payload(label: str, login: int) -> Mt5ProfileCreateRequest:
    return Mt5ProfileCreateRequest(label=label, login=login, password="broker-secret", server="Broker-Demo", primary_symbol="EURUSD", symbols=["EURUSD"], volume_lots=0.01)


def test_personal_tenants_and_profile_service_are_isolated() -> None:
    db, _ = database()
    auth = MobileAuthService()
    first = register(auth, db, "alice@example.com")
    second = register(auth, db, "bob@example.com")
    alice = auth.get_session_context(db, first["session"]["token"])["principal"]
    bob = auth.get_session_context(db, second["session"]["token"])["principal"]
    assert alice.tenant_id != bob.tenant_id
    assert alice.user_public_id != "alice"

    service = Mt5ProfileService(Settings(database_url="sqlite:///:memory:", mt5_profile_encryption_key=Fernet.generate_key().decode()))
    alice_profile = service.create_profile(db, profile_payload("Alice MT5", 1001), alice.scope)
    bob_profile = service.create_profile(db, profile_payload("Bob MT5", 2002), bob.scope)

    assert [item["label"] for item in service.list_profiles(db, alice.scope)] == ["Alice MT5"]
    assert [item["label"] for item in service.list_profiles(db, bob.scope)] == ["Bob MT5"]
    assert "owner_id" not in alice_profile
    assert "terminal_path" not in alice_profile
    try:
        service.get_profile(db, bob_profile["id"], alice.scope)
        raise AssertionError("cross-tenant profile lookup was not rejected")
    except ValueError as exc:
        assert str(exc) == "MT5 profile not found."
    db.close()


def test_worker_leases_and_runtime_commands_are_tenant_fenced() -> None:
    db, _ = database()
    auth = MobileAuthService()
    first = register(auth, db, "worker-a@example.com")
    second = register(auth, db, "worker-b@example.com")
    alice = auth.get_session_context(db, first["session"]["token"])["principal"]
    bob = auth.get_session_context(db, second["session"]["token"])["principal"]
    profiles = Mt5ProfileService(Settings(database_url="sqlite:///:memory:", mt5_profile_encryption_key=Fernet.generate_key().decode()))
    profile = profiles.create_profile(db, profile_payload("Worker A", 3003), alice.scope)
    profiles.activate_profile(db, profile["id"], alice.scope)

    leases = Mt5WorkerLeaseService(60)
    lease = leases.acquire(db, alice.scope, profile["id"], "worker-a")
    try:
        leases.acquire(db, alice.scope, profile["id"], "worker-b")
        raise AssertionError("a second worker acquired an active lease")
    except PermissionError:
        pass
    try:
        leases.heartbeat(db, bob.scope, profile["id"], "worker-a", lease.fencing_token)
        raise AssertionError("a foreign tenant heartbeated the lease")
    except PermissionError:
        pass

    runtime = TenantRuntimeService()
    runtime.enqueue(db, alice.scope, "SET_PAIRS", {"symbols": ["EURUSD"]}, "alice-pairs")
    runtime.enqueue(db, bob.scope, "SET_PAIRS", {"symbols": ["GBPUSD"]}, "bob-pairs")
    assert [item["payload"]["symbols"] for item in runtime.list_commands(db, alice.scope)] == [["EURUSD"]]
    assert [item["payload"]["symbols"] for item in runtime.list_commands(db, bob.scope)] == [["GBPUSD"]]
    db.close()


def test_profile_http_api_requires_authentication_and_ignores_spoofed_owner() -> None:
    db, _ = database()
    auth = MobileAuthService()
    first = register(auth, db, "api-a@example.com")
    second = register(auth, db, "api-b@example.com")
    settings = Settings(database_url="sqlite:///:memory:", mt5_profile_encryption_key=Fernet.generate_key().decode(), saas_cookie_secure=False)
    profiles = Mt5ProfileService(settings)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_mt5_profile_service] = lambda: profiles

    with TestClient(app) as client:
        app.state.mobile_auth_service = auth
        assert client.get("/api/mt5/profiles").status_code == 401
        payload = {"label": "Private A", "owner_id": "spoofed-b", "login": 4004, "password": "broker-secret", "server": "Broker-Demo", "symbols": ["EURUSD"], "volume_lots": 0.01, "set_active": False}
        created = client.post("/api/mt5/profiles", headers={"Authorization": f"Bearer {first['session']['token']}", "X-Owner-Id": "spoofed-b"}, json=payload)
        assert created.status_code == 200
        assert len(client.get("/api/mt5/profiles", headers={"Authorization": f"Bearer {first['session']['token']}"}).json()["items"]) == 1
        assert client.get("/api/mt5/profiles", headers={"Authorization": f"Bearer {second['session']['token']}"}).json()["items"] == []
        foreign_delete = client.request("DELETE", f"/api/mt5/profiles/{created.json()['item']['id']}", headers={"Authorization": f"Bearer {second['session']['token']}"}, json={})
        assert foreign_delete.status_code == 404
        assert foreign_delete.json()["detail"] == "MT5 profile not found."
    db.close()
