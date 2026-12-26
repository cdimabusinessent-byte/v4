from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AiCredential
from app.services.ai_client import validate_ai_url
from app.services.tenancy import TenantScope, set_database_tenant, record_tenant_audit


class AiCredentialService:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def encryption_ready(self) -> bool:
        try:
            self._fernet()
            return True
        except ValueError:
            return False

    def _fernet(self) -> Fernet:
        raw = self.settings.mt5_profile_encryption_key.strip()
        if not raw:
            raise ValueError("MT5 profile encryption key is not configured.")
        try:
            return Fernet(raw.encode("utf-8"))
        except Exception as exc:
            raise ValueError("MT5 profile encryption key is invalid.") from exc

    def get(self, db: Session, scope: TenantScope) -> AiCredential | None:
        set_database_tenant(db, scope.tenant_id)
        return db.scalar(select(AiCredential).where(AiCredential.tenant_id == scope.tenant_id))

    def save(self, db: Session, scope: TenantScope, *, api_key: str, model_id: str, api_url: str, enabled: bool = True) -> dict[str, Any]:
        set_database_tenant(db, scope.tenant_id)
        fernet = self._fernet()
        cleaned_url = (api_url or "").strip()
        if cleaned_url:
            validate_ai_url(cleaned_url)
        existing = self.get(db, scope)
        encrypted = fernet.encrypt(api_key.encode("utf-8")).decode("utf-8") if api_key else ""
        if existing is None:
            row = AiCredential(
                tenant_id=scope.tenant_id,
                api_key_encrypted=encrypted,
                model_id=model_id.strip(),
                api_url=cleaned_url,
                enabled=bool(enabled),
            )
            db.add(row)
        else:
            if api_key:
                existing.api_key_encrypted = encrypted
            existing.model_id = model_id.strip() or existing.model_id
            existing.api_url = cleaned_url or existing.api_url
            existing.enabled = bool(enabled)
            existing.updated_at = datetime.now(UTC)
            db.add(existing)
            row = existing
        db.commit()
        db.refresh(row)
        record_tenant_audit(db, scope, action="AI_CREDENTIAL_SAVED", resource_type="AI_CREDENTIAL", resource_id=row.id)
        return self._serialize(row)

    def decrypt_api_key(self, row: AiCredential) -> str:
        if not row.api_key_encrypted:
            return ""
        return self._fernet().decrypt(row.api_key_encrypted.encode("utf-8")).decode("utf-8")

    def is_enabled(self, db: Session, scope: TenantScope) -> bool:
        """True when the tenant has its own enabled key stored (BYOK)."""
        try:
            row = self.get(db, scope)
        except Exception:
            return False
        return bool(row is not None and row.enabled and row.api_key_encrypted)

    def resolve(self, db: Session, scope: TenantScope) -> tuple[str, str, str, bool]:
        """Return (api_key, model_id, api_url, enabled). Empty key when disabled."""
        try:
            row = self.get(db, scope)
        except Exception:
            return "", "", "", False
        if row is None:
            return "", "", "", False
        if not row.enabled:
            return "", row.model_id, row.api_url, False
        key = self.decrypt_api_key(row)
        if not key:
            return "", row.model_id, row.api_url, False
        return key, row.model_id, row.api_url, True

    def _serialize(self, row: AiCredential) -> dict[str, Any]:
        return {
            "id": row.id,
            "model_id": row.model_id,
            "api_url": row.api_url,
            "enabled": bool(row.enabled),
            "api_key_configured": bool(row.api_key_encrypted),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
