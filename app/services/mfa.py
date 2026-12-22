"""TOTP-based multi-factor authentication with recovery codes."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AppUser, MfaChallenge, MfaCredential


def _now() -> datetime:
    return datetime.now(UTC)


class MfaService:
    def __init__(
        self,
        settings: Any = None,
        encryption_key: str | None = None,
        issuer: str = "Beacon",
        digits: int = 6,
        step: int = 30,
        window: int = 1,
    ):
        self.issuer = issuer
        self.digits = digits
        self.step = step
        self.window = window
        self._settings = settings
        self._encryption_key = encryption_key

    def _raw_key(self) -> str:
        if self._encryption_key:
            return self._encryption_key.strip()
        settings = self._settings
        if settings is None:
            try:
                settings = get_settings()
            except Exception:
                settings = None
        if settings is not None and getattr(settings, "mt5_profile_encryption_key", None):
            return str(settings.mt5_profile_encryption_key).strip()
        return os.environ.get("MT5_PROFILE_ENCRYPTION_KEY", "").strip()

    def _fernet(self) -> Fernet | None:
        raw = self._raw_key()
        if not raw:
            return None
        try:
            return Fernet(raw.encode("utf-8"))
        except Exception:
            return None

    def _encrypt(self, value: str | None) -> str | None:
        if value is None:
            return None
        fernet = self._fernet()
        if fernet is None:
            return value
        return fernet.encrypt(value.encode("utf-8")).decode("utf-8")

    def _decrypt(self, value: str | None) -> str | None:
        if value is None:
            return None
        fernet = self._fernet()
        if fernet is None:
            return value
        try:
            return fernet.decrypt(value.encode("utf-8")).decode("utf-8")
        except Exception:
            return value

    # --- TOTP helpers -----------------------------------------------------

    @staticmethod
    def generate_secret() -> str:
        return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")

    def _key(self, secret: str) -> bytes:
        padding = "=" * (-len(secret) % 8)
        return base64.b32decode(secret + padding)

    def totp_code(self, secret: str, timestamp: int | None = None) -> str:
        if timestamp is None:
            timestamp = int(time.time())
        counter = timestamp // self.step
        key = self._key(secret)
        msg = struct.pack(">Q", counter)
        digest = __import__("hmac").new(key, msg, hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10 ** self.digits)
        return f"{code_int:0{self.digits}d}"

    def verify_totp(self, secret: str, code: str) -> bool:
        code = str(code or "").strip()
        if not code.isdigit() or len(code) != self.digits:
            return False
        now = int(time.time())
        for offset in range(-self.window, self.window + 1):
            if self.totp_code(secret, now + offset * self.step) == code:
                return True
        return False

    def otpauth_uri(self, secret: str, account: str) -> str:
        from urllib.parse import quote

        label = f"{self.issuer}:{account}"
        return (
            f"otpauth://totp/{quote(label)}?secret={secret}&issuer={quote(self.issuer)}"
            f"&algorithm=SHA1&digits={self.digits}&period={self.step}"
        )

    # --- recovery codes ---------------------------------------------------

    @staticmethod
    def generate_recovery_codes(count: int = 10) -> list[str]:
        codes: list[str] = []
        for _ in range(count):
            raw = secrets.token_hex(5)
            codes.append(f"{raw[:5]}-{raw[5:]}")
        return codes

    @staticmethod
    def _hash_code(code: str) -> str:
        return hashlib.sha256(code.strip().lower().encode("utf-8")).hexdigest()

    # --- credential storage ----------------------------------------------

    def get_credential(self, db: Session, user_id: int) -> MfaCredential | None:
        return db.scalar(select(MfaCredential).where(MfaCredential.user_id == user_id))

    def setup(self, db: Session, user: AppUser) -> dict[str, Any]:
        secret = self.generate_secret()
        codes = self.generate_recovery_codes()
        cred = self.get_credential(db, user.id)
        if cred is None:
            cred = MfaCredential(user_id=user.id)
            db.add(cred)
        cred.pending_secret = self._encrypt(secret)
        cred.totp_secret = None
        cred.recovery_code_hashes = self._encrypt(json.dumps([self._hash_code(c) for c in codes]))
        cred.enabled = False
        cred.updated_at = _now()
        db.commit()
        db.refresh(cred)
        return {
            "secret": secret,
            "otpauth_uri": self.otpauth_uri(secret, user.email),
            "recovery_codes": codes,
        }

    def verify_setup(self, db: Session, user: AppUser, code: str) -> bool:
        cred = self.get_credential(db, user.id)
        if cred is None or not cred.pending_secret:
            return False
        pending = self._decrypt(cred.pending_secret)
        if pending is None or not self.verify_totp(pending, code):
            return False
        cred.totp_secret = self._encrypt(pending)
        cred.pending_secret = None
        cred.enabled = True
        cred.updated_at = _now()
        db.commit()
        return True

    def verify_code(self, db: Session, user_id: int, code: str) -> bool:
        cred = self.get_credential(db, user_id)
        if cred is None or not cred.enabled or not cred.totp_secret:
            return False
        code = str(code or "").strip()
        secret = self._decrypt(cred.totp_secret)
        # TOTP
        if secret is not None and self.verify_totp(secret, code):
            return True
        # recovery code
        hashes_json = self._decrypt(cred.recovery_code_hashes) or "[]"
        hashes = json.loads(hashes_json)
        hashed = self._hash_code(code)
        if hashed in hashes:
            hashes.remove(hashed)
            cred.recovery_code_hashes = self._encrypt(json.dumps(hashes))
            cred.updated_at = _now()
            db.commit()
            return True
        return False

    def regenerate_recovery_codes(self, db: Session, user: AppUser) -> list[str]:
        cred = self.get_credential(db, user.id)
        if cred is None or not cred.enabled:
            raise ValueError("MFA is not enabled.")
        codes = self.generate_recovery_codes()
        cred.recovery_code_hashes = self._encrypt(json.dumps([self._hash_code(c) for c in codes]))
        cred.updated_at = _now()
        db.commit()
        return codes

    def disable(self, db: Session, user: AppUser, code: str) -> bool:
        if not self.verify_code(db, user.id, code):
            return False
        cred = self.get_credential(db, user.id)
        if cred is not None:
            db.delete(cred)
            db.commit()
        return True

    # --- challenge tokens for login --------------------------------------

    def create_challenge(self, db: Session, user_id: int, ttl_minutes: int = 5) -> str:
        token = secrets.token_urlsafe(32)
        challenge = MfaChallenge(
            user_id=user_id,
            token_hash=self._hash_code(token),
            expires_at=_now() + timedelta(minutes=ttl_minutes),
        )
        db.add(challenge)
        db.commit()
        return token

    def invalidate_challenge(self, db: Session, token: str) -> None:
        """Mark a challenge as used so it cannot be retried. Idempotent."""
        hashed = self._hash_code(token)
        challenge = db.scalar(select(MfaChallenge).where(MfaChallenge.token_hash == hashed))
        if challenge is not None and challenge.used_at is None:
            challenge.used_at = _now()
            db.add(challenge)
            db.commit()

    def verify_challenge(self, db: Session, token: str, code: str) -> AppUser | None:
        hashed = self._hash_code(token)
        challenge = db.scalar(select(MfaChallenge).where(MfaChallenge.token_hash == hashed))
        if challenge is None or challenge.used_at is not None:
            return None
        expires_at = challenge.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < _now():
            return None
        user = db.get(AppUser, challenge.user_id)
        if user is None or not user.is_active:
            return None
        if not self.verify_code(db, user.id, code):
            return None
        challenge.used_at = _now()
        db.commit()
        return user
