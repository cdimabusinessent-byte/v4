from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppUser, MobileSession, PasswordResetToken, RegistrationInvite, Tenant, TenantMembership
from app.schemas import MobileAuthLoginRequest, MobileAuthRegisterRequest
from app.services.plans import provision_tenant_plan
from app.services.mfa import MfaService
from app.services.tenancy import CurrentPrincipal, require_active_membership, set_database_tenant


class MobileAuthService:
    def __init__(
        self,
        settings: Any = None,
        session_days: int = 30,
        max_active_sessions_per_user: int = 5,
        revoked_retention_days: int = 7,
        password_reset_hours: int = 24,
        invite_days: int = 14,
    ):
        self.settings = settings
        self.session_days = max(1, int(session_days))
        self.max_active_sessions_per_user = max(1, int(max_active_sessions_per_user))
        self.revoked_retention_days = max(1, int(revoked_retention_days))
        self.password_reset_hours = max(1, int(password_reset_hours))
        self.invite_days = max(1, int(invite_days))

    def register_user(
        self,
        db: Session,
        payload: MobileAuthRegisterRequest,
        *,
        invite_code: str | None = None,
        invite_required: bool = False,
    ) -> dict[str, Any]:
        self.purge_stale_sessions(db)
        normalized_email = payload.email.strip().lower()
        existing = db.scalar(select(AppUser).where(AppUser.email == normalized_email))
        if existing is not None:
            raise ValueError("User already exists for that email.")
        invite: RegistrationInvite | None = None
        if invite_required:
            invite = self._claim_invite(db, invite_code)
            if invite is None:
                raise ValueError("A valid invite code is required to register.")

        public_id = str(uuid4())
        tenant_id = str(uuid4())
        owner_id = public_id
        tenant = Tenant(id=tenant_id, name=f"{payload.display_name or normalized_email.split('@')[0]} personal tenant", kind="PERSONAL", status="ACTIVE")
        user = AppUser(
            public_id=public_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            email=normalized_email,
            display_name=(payload.display_name or normalized_email.split("@")[0]).strip(),
            password_hash=self._hash_password(payload.password),
            is_active=True,
        )
        db.add(tenant)
        db.add(user)
        db.flush()
        db.add(TenantMembership(tenant_id=tenant_id, user_id=user.id, role="OWNER", status="ACTIVE"))
        provision_tenant_plan(db, tenant_id)
        if invite is not None:
            invite.used_at = datetime.now(UTC)
            invite.used_by_email = normalized_email
            db.add(invite)
        referral_code = getattr(payload, "referral_code", None)
        if referral_code:
            try:
                from app.services.referrals import attribute_referral

                attribute_referral(
                    db,
                    code=str(referral_code),
                    referred_tenant_id=tenant_id,
                    referred_user_id=user.id,
                    referred_email=normalized_email,
                )
            except Exception:
                pass
        db.commit()
        db.refresh(user)

        session = self._create_session(db, user=user, device_name=payload.device_name)
        return {
            "user": self._serialize_user(user),
            "session": session,
        }

    def login_user(self, db: Session, payload: MobileAuthLoginRequest) -> dict[str, Any]:
        self.purge_stale_sessions(db)
        normalized_email = payload.email.strip().lower()
        user = db.scalar(select(AppUser).where(AppUser.email == normalized_email))
        if user is None or not user.is_active:
            raise ValueError("Invalid email or password.")
        if not self._verify_password(payload.password, user.password_hash):
            raise ValueError("Invalid email or password.")
        if not user.password_hash.startswith("scrypt$"):
            user.password_hash = self._hash_password(payload.password)
            db.add(user)
            db.commit()

        # Repair an account the old invite accept flow moved home, so this
        # sign-in opens the personal workspace again. Idempotent: a person
        # whose home was never moved is untouched.
        from app.services.members import repair_home_tenants

        try:
            repaired = repair_home_tenants(db, emails=[user.email])
            if repaired["repaired"]:
                db.commit()
                db.refresh(user)
        except Exception:
            db.rollback()

        mfa_service = MfaService(settings=self.settings)
        mfa_cred = mfa_service.get_credential(db, user.id)
        if mfa_cred is not None and mfa_cred.enabled and not getattr(payload, "workspaces_only", False):
            code = getattr(payload, "mfa_code", None)
            if not code:
                token = mfa_service.create_challenge(db, user.id)
                return {"mfa_required": True, "mfa_token": token}
            if not mfa_service.verify_code(db, user.id, code):
                raise ValueError("Invalid MFA code.")

        # Probe call for the web sign-in picker: the password has passed,
        # so the workspace list may be shown. No session is created here;
        # the real sign-in that follows opens the chosen workspace.
        if getattr(payload, "workspaces_only", False):
            return {"workspaces": self.list_workspaces(db, user.id)}

        session = self._create_session(db, user=user, device_name=payload.device_name, tenant_id=self._resolve_home_or_chosen_tenant(db, user, getattr(payload, "tenant_id", None)))
        return {
            "user": self._serialize_user(user),
            "session": session,
            "workspaces": self.list_workspaces(db, user.id),
        }

    def _resolve_home_or_chosen_tenant(self, db: Session, user: AppUser, requested: str | None) -> str:
        """Home workspace by default, or a chosen workspace the user belongs to."""
        choice = str(requested or "").strip()
        if not choice:
            return user.tenant_id
        require_active_membership(db, tenant_id=choice, user_id=user.id)
        return choice

    def list_workspaces(self, db: Session, user_id: int) -> list[dict[str, Any]]:
        """Every active workspace this person belongs to, home first."""
        user = db.get(AppUser, user_id)
        if user is None:
            return []
        rows = db.execute(
            select(TenantMembership, Tenant).join(Tenant, Tenant.id == TenantMembership.tenant_id).where(
                TenantMembership.user_id == user.id,
                TenantMembership.status == "ACTIVE",
            )
        ).all()
        items = []
        for membership, tenant in rows:
            items.append(
                {
                    "id": membership.tenant_id,
                    "tenant_id": membership.tenant_id,
                    "name": tenant.name if tenant else membership.tenant_id,
                    "role": membership.role,
                    "is_home": membership.tenant_id == user.tenant_id,
                }
            )
        items.sort(key=lambda item: (not item["is_home"], item["name"]))
        return items

    def switch_workspace_session(self, db: Session, principal: CurrentPrincipal, tenant_id: str) -> dict[str, Any]:
        """New session in one workspace this person already belongs to."""
        user = db.get(AppUser, principal.user_id)
        if user is None or not user.is_active:
            raise ValueError("Session user is unavailable.")
        target = str(tenant_id or "").strip()
        if not target:
            raise ValueError("A workspace is required.")
        require_active_membership(db, tenant_id=target, user_id=user.id)
        session = self._create_session(db, user=user, tenant_id=target)
        return {
            "user": self._serialize_user(user),
            "session": session,
            "tenant_id": target,
        }

    def create_password_reset_token(self, db: Session, email: str) -> str | None:
        """Create a one-time reset token for an active user, or None.

        The caller must deliver the token out of band (email). It is returned
        here so a test or a mailer can send it; it is never logged.
        """
        self.purge_stale_sessions(db)
        user = db.scalar(select(AppUser).where(AppUser.email == email.strip().lower()))
        if user is None or not user.is_active:
            return None
        raw_token = secrets.token_urlsafe(32)
        row = PasswordResetToken(
            user_id=user.id,
            token_hash=self._hash_token(raw_token),
            expires_at=datetime.now(UTC) + timedelta(hours=self.password_reset_hours),
        )
        db.add(row)
        db.commit()
        return raw_token

    def reset_password(self, db: Session, raw_token: str, new_password: str) -> bool:
        """Set a new password from a one-time token and revoke all sessions."""
        if not raw_token.strip():
            raise ValueError("Password reset token is required.")
        if len(new_password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        token_hash = self._hash_token(raw_token)
        row = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash))
        if row is None or row.used_at is not None:
            raise ValueError("Password reset token is invalid or already used.")
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise ValueError("Password reset token has expired.")
        user = db.get(AppUser, row.user_id)
        if user is None or not user.is_active:
            raise ValueError("Password reset token is invalid or already used.")
        user.password_hash = self._hash_password(new_password)
        user.updated_at = datetime.now(UTC)
        db.add(user)
        row.used_at = datetime.now(UTC)
        db.add(row)
        # Every old session dies with the password change.
        sessions = db.scalars(
            select(MobileSession).where(MobileSession.user_id == user.id, MobileSession.revoked_at.is_(None))
        ).all()
        now = datetime.now(UTC)
        for session in sessions:
            session.revoked_at = now
            db.add(session)
        db.commit()
        return True

    def create_registration_invite(
        self, db: Session, *, created_by_user_id: int | None = None
    ) -> str:
        """Mint one invite code. The plain code is returned once, to its creator."""
        self.purge_stale_sessions(db)
        raw_code = secrets.token_urlsafe(24)
        row = RegistrationInvite(
            code_hash=self._hash_token(raw_code),
            created_by_user_id=created_by_user_id,
            expires_at=datetime.now(UTC) + timedelta(days=self.invite_days),
        )
        db.add(row)
        db.commit()
        return raw_code

    def _claim_invite(self, db: Session, invite_code: str | None) -> RegistrationInvite | None:
        code = (invite_code or "").strip()
        if not code:
            return None
        row = db.scalar(
            select(RegistrationInvite).where(RegistrationInvite.code_hash == self._hash_token(code))
        )
        if row is None or row.used_at is not None:
            return None
        if row.expires_at is not None:
            expires_at = row.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= datetime.now(UTC):
                return None
        return row

    def get_session_context(self, db: Session, raw_token: str) -> dict[str, Any]:
        self.purge_stale_sessions(db)
        if not raw_token.strip():
            raise ValueError("Session token is required.")
        token_hash = self._hash_token(raw_token)
        session = db.scalar(select(MobileSession).where(MobileSession.token_hash == token_hash))
        if session is None:
            raise ValueError("Invalid session token.")
        if session.revoked_at is not None:
            raise ValueError("Session has been revoked.")
        expires_at = session.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise ValueError("Session has expired.")

        user = db.get(AppUser, session.user_id) if session.user_id else db.scalar(select(AppUser).where(AppUser.owner_id == session.owner_id))
        if user is None or not user.is_active:
            raise ValueError("Session user is unavailable.")
        # A session belongs to one tenant: the tenant on the session row.
        # Sign-in stamps the chosen workspace (home by default). Accepting a
        # team invite never rewrites this or the user's home tenant.
        tenant_id = session.tenant_id or user.tenant_id
        membership = require_active_membership(db, tenant_id=tenant_id, user_id=user.id)
        set_database_tenant(db, tenant_id)

        return {
            "owner_id": user.owner_id,
            "tenant_id": tenant_id,
            "principal": CurrentPrincipal(
                user_id=user.id,
                user_public_id=user.public_id,
                tenant_id=tenant_id,
                role=membership.role,
                session_id=session.id,
                email=user.email,
                display_name=user.display_name,
            ),
            "user": self._serialize_user(user),
            "session": self._serialize_session_record(session),
        }

    def revoke_session_by_id(self, db: Session, session_id: int) -> dict[str, Any]:
        session = db.get(MobileSession, session_id)
        if session is None:
            raise ValueError("Invalid session token.")
        session.revoked_at = datetime.now(UTC)
        db.add(session)
        db.commit()
        db.refresh(session)
        return self._serialize_session_record(session)

    def revoke_session(self, db: Session, raw_token: str) -> dict[str, Any]:
        self.purge_stale_sessions(db)
        token_hash = self._hash_token(raw_token)
        session = db.scalar(select(MobileSession).where(MobileSession.token_hash == token_hash))
        if session is None:
            raise ValueError("Invalid session token.")
        session.revoked_at = datetime.now(UTC)
        db.add(session)
        db.commit()
        db.refresh(session)
        return self._serialize_session_record(session)

    def purge_stale_sessions(self, db: Session) -> int:
        now = datetime.now(UTC)
        retention_cutoff = now - timedelta(days=self.revoked_retention_days)
        stale_sessions = db.scalars(
            select(MobileSession).where(
                (MobileSession.expires_at <= now)
                | ((MobileSession.revoked_at.is_not(None)) & (MobileSession.revoked_at <= retention_cutoff))
            )
        ).all()
        if not stale_sessions:
            return 0

        for session in stale_sessions:
            db.delete(session)
        db.commit()
        return len(stale_sessions)

    def list_sessions(self, db: Session, principal: CurrentPrincipal) -> list[dict[str, Any]]:
        sessions = db.scalars(select(MobileSession).where(MobileSession.user_id == principal.user_id).order_by(MobileSession.created_at.desc())).all()
        return [self._serialize_session_record(item) for item in sessions]

    def revoke_all_sessions(self, db: Session, principal: CurrentPrincipal, *, except_session_id: int | None = None) -> int:
        sessions = db.scalars(select(MobileSession).where(MobileSession.user_id == principal.user_id, MobileSession.revoked_at.is_(None))).all()
        now = datetime.now(UTC)
        changed = 0
        for session in sessions:
            if except_session_id is not None and session.id == except_session_id:
                continue
            session.revoked_at = now
            db.add(session)
            changed += 1
        db.commit()
        return changed

    def _create_session(self, db: Session, user: AppUser, device_name: str | None = None, tenant_id: str | None = None) -> dict[str, Any]:
        self._trim_active_sessions(db, user.owner_id)
        raw_token = secrets.token_urlsafe(32)
        session = MobileSession(
            user_id=user.id,
            tenant_id=str(tenant_id or user.tenant_id),
            owner_id=user.owner_id,
            token_hash=self._hash_token(raw_token),
            device_name=(device_name or "").strip() or None,
            expires_at=datetime.now(UTC) + timedelta(days=self.session_days),
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        return {
            **self._serialize_session_record(session),
            "token": raw_token,
        }

    def _trim_active_sessions(self, db: Session, owner_id: str) -> None:
        now = datetime.now(UTC)
        active_sessions = db.scalars(
            select(MobileSession)
            .where(
                MobileSession.owner_id == owner_id,
                MobileSession.revoked_at.is_(None),
                MobileSession.expires_at > now,
            )
            .order_by(MobileSession.created_at.asc(), MobileSession.id.asc())
        ).all()
        overflow = max(0, len(active_sessions) - self.max_active_sessions_per_user + 1)
        if overflow == 0:
            return

        for session in active_sessions[:overflow]:
            db.delete(session)
        db.flush()

    def _build_owner_id(self, email: str, db: Session) -> str:
        base = email.split("@")[0]
        normalized = "".join(char.lower() if char.isalnum() else "-" for char in base).strip("-") or "user"
        candidate = normalized[:64]
        suffix = 1
        while db.scalar(select(AppUser).where(AppUser.owner_id == candidate)) is not None:
            suffix += 1
            candidate = f"{normalized[:56]}-{suffix}"
        return candidate

    def _hash_password(self, password: str) -> str:
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return f"scrypt$16384$8$1${salt.hex()}${digest.hex()}"

    def _verify_password(self, password: str, stored_hash: str) -> bool:
        if stored_hash.startswith("scrypt$"):
            try:
                _, n, r, p, salt_hex, expected_hex = stored_hash.split("$", 5)
                digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32)
            except (ValueError, TypeError):
                return False
            return hmac.compare_digest(digest.hex(), expected_hex)
        try:
            salt, expected_hex = stored_hash.split("$", 1)
        except ValueError:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
        return hmac.compare_digest(digest.hex(), expected_hex)

    def _hash_token(self, raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    def _serialize_user(self, user: AppUser) -> dict[str, Any]:
        return {
            "user_id": user.public_id,
            "tenant_id": user.tenant_id,
            "owner_id": user.owner_id,
            "email": user.email,
            "display_name": user.display_name,
            "is_active": bool(user.is_active),
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }

    def _serialize_session_record(self, session: MobileSession) -> dict[str, Any]:
        return {
            "session_id": session.id,
            "tenant_id": session.tenant_id,
            "owner_id": session.owner_id,
            "device_name": session.device_name,
            "expires_at": session.expires_at.isoformat() if session.expires_at else None,
            "revoked_at": session.revoked_at.isoformat() if session.revoked_at else None,
            "created_at": session.created_at.isoformat() if session.created_at else None,
        }
