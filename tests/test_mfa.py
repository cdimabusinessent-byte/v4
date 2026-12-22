from __future__ import annotations

import os
import time

from cryptography.fernet import Fernet

TEST_KEY = Fernet.generate_key().decode("utf-8")
os.environ.setdefault("MT5_PROFILE_ENCRYPTION_KEY", TEST_KEY)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.main import create_app, get_db
from app.models import AppUser, Base, MfaChallenge, MfaCredential
from app.schemas import MobileAuthRegisterRequest
from app.services.auth import MobileAuthService
from cryptography.fernet import Fernet

from app.services.mfa import MfaService

TEST_KEY = Fernet.generate_key().decode("utf-8")


def make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    return factory(), factory


def register(auth, db, email):
    return auth.register_user(
        db,
        MobileAuthRegisterRequest(email=email, password="correct-horse-battery-staple", display_name=email.split("@")[0], device_name="test"),
    )


def test_mfa_setup_verify_and_disable():
    db, factory = make_db()
    auth = MobileAuthService()
    result = register(auth, db, "alice@example.com")
    user = db.get(AppUser, result["user"]["user_id"] if "user_id" in result["user"] else None)
    # AppUser primary key is id; find by email
    user = db.query(AppUser).filter(AppUser.email == "alice@example.com").first()
    assert user is not None

    service = MfaService(encryption_key=TEST_KEY)
    setup = service.setup(db, user)
    assert "secret" in setup and "recovery_codes" in setup
    assert len(setup["recovery_codes"]) == 10

    # wrong code fails
    assert service.verify_setup(db, user, "000000") is False
    cred = service.get_credential(db, user.id)
    assert cred is not None and cred.enabled is False

    # correct code enables
    code = service.totp_code(setup["secret"])
    assert service.verify_setup(db, user, code) is True
    cred = service.get_credential(db, user.id)
    assert cred is not None and cred.enabled is True and cred.totp_secret is not None

    # disable requires valid code
    assert service.disable(db, user, "000000") is False
    new_code = service.totp_code(service._decrypt(cred.totp_secret))

    assert service.disable(db, user, new_code) is True
    assert service.get_credential(db, user.id) is None


def test_mfa_recovery_code_consumed():
    db, factory = make_db()
    auth = MobileAuthService()
    register(auth, db, "bob@example.com")
    user = db.query(AppUser).filter(AppUser.email == "bob@example.com").first()
    service = MfaService(encryption_key=TEST_KEY)
    setup = service.setup(db, user)
    code = service.totp_code(setup["secret"])
    service.verify_setup(db, user, code)
    recovery = setup["recovery_codes"][0]

    # recovery code works once
    assert service.verify_code(db, user.id, recovery) is True
    # second use fails
    assert service.verify_code(db, user.id, recovery) is False


def test_mfa_login_challenge_flow():
    db, factory = make_db()
    auth = MobileAuthService()
    register(auth, db, "carol@example.com")
    user = db.query(AppUser).filter(AppUser.email == "carol@example.com").first()
    service = MfaService(encryption_key=TEST_KEY)
    setup = service.setup(db, user)
    service.verify_setup(db, user, service.totp_code(setup["secret"]))

    # login without mfa_code returns challenge
    from app.schemas import MobileAuthLoginRequest

    payload = MobileAuthLoginRequest(email="carol@example.com", password="correct-horse-battery-staple", device_name="test")
    result = auth.login_user(db, payload)
    assert result.get("mfa_required") is True
    token = result["mfa_token"]

    # verify challenge with TOTP
    verified_user = service.verify_challenge(db, token, service.totp_code(setup["secret"]))
    assert verified_user is not None
    assert verified_user.id == user.id

    # token cannot be reused
    assert service.verify_challenge(db, token, service.totp_code(setup["secret"])) is None


def test_mfa_api_endpoints():
    import os
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app, get_db
    from app.models import AppUser
    from app.services.auth import MobileAuthService

    db, _ = make_db()
    auth = MobileAuthService()
    reg = register(auth, db, "mfaapi@example.com")
    user = db.query(AppUser).filter(AppUser.email == "mfaapi@example.com").first()

    settings = Settings(database_url="sqlite:///:memory:", saas_cookie_secure=False, mt5_profile_encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"])
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        app.state.settings = settings
        app.state.mobile_auth_service = auth
        # log in to get bearer token
        login = auth.login_user(db, __import__("app.schemas", fromlist=["MobileAuthLoginRequest"]).MobileAuthLoginRequest(email="mfaapi@example.com", password="correct-horse-battery-staple"))
        token = login["session"]["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # setup
        r = client.post("/api/me/mfa/setup", headers=headers)
        assert r.status_code == 200
        body = r.json()
        secret = body["secret"]
        from app.services.mfa import MfaService

        svc = MfaService(encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"])
        code = svc.totp_code(secret)

        # verify-setup wrong
        r = client.post("/api/me/mfa/verify-setup", headers=headers, json={"code": "000000"})
        assert r.status_code == 400
        # verify-setup right
        r = client.post("/api/me/mfa/verify-setup", headers=headers, json={"code": code})
        assert r.status_code == 200
        assert r.json()["status"] == "mfa_enabled"

        # login now requires MFA
        r = client.post("/api/auth/login", json={"email": "mfaapi@example.com", "password": "correct-horse-battery-staple"})
        assert r.status_code == 200
        assert r.json().get("mfa_required") is True
        mfa_token = r.json()["mfa_token"]

        # verify challenge
        new_code = svc.totp_code(secret)
        r = client.post("/api/auth/mfa/verify", json={"mfa_token": mfa_token, "code": new_code})
        assert r.status_code == 200
        assert "csrf_token" in r.json()
        headers["X-CSRF-Token"] = r.json()["csrf_token"]

        # disable
        r = client.post("/api/me/mfa/disable", headers=headers, json={"code": "000000"})
        assert r.status_code == 400
        r = client.post("/api/me/mfa/disable", headers=headers, json={"code": svc.totp_code(secret)})
        assert r.status_code == 200
        assert r.json()["status"] == "mfa_disabled"
    db.close()


def test_mfa_recovery_codes_download_and_email():
    import os
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app, get_db
    from app.models import AppUser, MfaCredential
    from app.services.auth import MobileAuthService
    from app.services.mfa import MfaService

    db, _ = make_db()
    auth = MobileAuthService()
    register(auth, db, "recover@example.com")
    user = db.query(AppUser).filter(AppUser.email == "recover@example.com").first()

    settings = Settings(database_url="sqlite:///:memory:", saas_cookie_secure=False, mt5_profile_encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"])
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db

    delivered = {}

    def fake_deliver(email, codes):
        delivered["email"] = email
        delivered["codes"] = list(codes)

    with TestClient(app) as client:
        app.state.settings = settings
        app.state.mobile_auth_service = auth
        app.state.mfa_recovery_deliver = fake_deliver
        login = auth.login_user(db, __import__("app.schemas", fromlist=["MobileAuthLoginRequest"]).MobileAuthLoginRequest(email="recover@example.com", password="correct-horse-battery-staple"))
        token = login["session"]["token"]
        headers = {"Authorization": f"Bearer {token}"}

        svc = MfaService(encryption_key=os.environ["MT5_PROFILE_ENCRYPTION_KEY"])
        setup = svc.setup(db, user)
        svc.verify_setup(db, user, svc.totp_code(setup["secret"]))
        code = svc.totp_code(setup["secret"])

        # download path
        r = client.post("/api/me/mfa/recovery-codes", headers=headers, json={"code": code, "delivery": "download"})
        assert r.status_code == 200
        new_codes = r.json()["recovery_codes"]
        assert len(new_codes) == 10

        # stored hashes only: plaintext codes not in db
        cred = db.query(MfaCredential).filter(MfaCredential.user_id == user.id).first()
        stored = svc._decrypt(cred.recovery_code_hashes)
        for c in new_codes:
            assert svc._hash_code(c) in __import__("json").loads(stored)

        # email path
        r = client.post("/api/me/mfa/recovery-codes", headers=headers, json={"code": svc.totp_code(setup["secret"]), "delivery": "email"})
        # need fresh code? totp may be same within window; if expired, use recovery not needed. Ensure success:
        if r.status_code != 200:
            # retry with a fresh totp
            r = client.post("/api/me/mfa/recovery-codes", headers=headers, json={"code": svc.totp_code(setup["secret"]), "delivery": "email"})
        assert r.status_code == 200
        assert r.json()["status"] == "sent"
        assert delivered["email"] == "recover@example.com"
        assert len(delivered["codes"]) == 10
    db.close()
