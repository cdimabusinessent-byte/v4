"""Personal API keys for the tenant API (M6).

A key is plain text once. The database stores only a hash and a short
prefix for the list. Nobody can read the plain key back.

Keys need the ``api.access`` plan feature (Desk and Enterprise). A key
works only for its own tenant and user. Revoking a key stops it at once.

Every key has a list of write scopes. No scopes means read-only. Reads
stay open for every active key. A route must ask for one named scope to
accept a key on a write; all other writes stay session-only.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PersonalApiKey
from app.services.entitlements import require_feature
from app.services.tenancy import CurrentPrincipal, TenantScope, record_tenant_audit

KEY_PREFIX_LEN = 12

API_KEY_SCOPES = frozenset(
    {
        "operations.write",
        "trading.write",
        "risk.write",
        "research.write",
        "strategies.write",
        "settings.write",
    }
)


class ApiKeyError(ValueError):
    """A key request the server refuses, in plain words."""


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def normalize_scopes(scopes: Iterable[str] | None) -> list[str]:
    """Return a sorted, unique scope list. Refuse unknown scope names."""
    if scopes is None:
        return []
    cleaned: set[str] = set()
    for raw in scopes:
        value = str(raw or "").strip()
        if not value:
            continue
        if value not in API_KEY_SCOPES:
            raise ApiKeyError(f"Unknown API key scope: {value}.")
        cleaned.add(value)
    return sorted(cleaned)


def parse_scopes(stored: str | None) -> frozenset[str]:
    """Read stored scopes JSON. A missing or corrupt value means no scopes."""
    try:
        data = json.loads(stored or "[]")
    except (TypeError, ValueError):
        return frozenset()
    if not isinstance(data, list):
        return frozenset()
    return frozenset(item for item in data if isinstance(item, str) and item in API_KEY_SCOPES)


def _row(item: PersonalApiKey) -> dict[str, Any]:
    created = _aware(item.created_at)
    used = _aware(item.last_used_at)
    revoked = _aware(item.revoked_at)
    return {
        "id": item.id,
        "label": item.label,
        "key_prefix": item.key_prefix,
        "status": item.status,
        "scopes": sorted(parse_scopes(item.scopes)),
        "created_at": created.isoformat() if created else None,
        "last_used_at": used.isoformat() if used else None,
        "revoked_at": revoked.isoformat() if revoked else None,
    }


def create_key(
    db: Session,
    principal: CurrentPrincipal,
    label: str | None = None,
    scopes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Create a key. Returns the plain key once, with the row summary."""
    scope: TenantScope = principal.scope
    if str(principal.role or "").upper() not in {"OWNER", "ADMIN"}:
        raise ApiKeyError("Only the owner or an admin can create API keys.")
    require_feature(db, scope, "api.access")
    clean_scopes = normalize_scopes(scopes)
    raw = "beacon_" + secrets.token_urlsafe(32)
    label = (label or "My key").strip()[:120] or "My key"
    row = PersonalApiKey(
        tenant_id=scope.tenant_id,
        user_id=principal.user_id,
        label=label,
        key_hash=_hash_key(raw),
        key_prefix=raw[:KEY_PREFIX_LEN],
        status="ACTIVE",
        scopes=json.dumps(clean_scopes),
    )
    db.add(row)
    db.flush()
    record_tenant_audit(
        db,
        scope,
        action="API_KEY_CREATED",
        resource_type="personal_api_key",
        resource_id=str(row.id),
        details={"label": label, "scopes": clean_scopes},
        commit=False,
    )
    db.commit()
    out = _row(row)
    out["key"] = raw
    out["message"] = "Key created. Copy it now. Beacon stores only a hash and cannot show it again."
    return out


def list_keys(db: Session, principal: CurrentPrincipal) -> dict[str, Any]:
    """List this user's keys in this tenant. Never returns plain keys.

    Listing and revoking are not plan-gated. A downgraded owner must still
    see and kill every key they made, including a leaked one. Only creating
    a key needs ``api.access``.
    """
    scope: TenantScope = principal.scope
    rows = db.scalars(
        select(PersonalApiKey)
        .where(PersonalApiKey.tenant_id == scope.tenant_id, PersonalApiKey.user_id == principal.user_id)
        .order_by(PersonalApiKey.created_at.desc(), PersonalApiKey.id.desc())
    ).all()
    return {"keys": [_row(r) for r in rows]}


def revoke_key(db: Session, principal: CurrentPrincipal, key_id: int) -> dict[str, Any]:
    """Revoke one of this user's keys. Other tenants' keys are not found.

    Revoking is never plan-gated. A downgraded owner must still be able to
    kill a leaked key at once.
    """
    scope: TenantScope = principal.scope
    row = db.scalar(
        select(PersonalApiKey).where(
            PersonalApiKey.id == key_id,
            PersonalApiKey.tenant_id == scope.tenant_id,
            PersonalApiKey.user_id == principal.user_id,
        )
    )
    if row is None:
        raise ApiKeyError("Key not found.")
    if row.status != "REVOKED":
        row.status = "REVOKED"
        row.revoked_at = _now()
        db.add(row)
        record_tenant_audit(db, scope, action="API_KEY_REVOKED", resource_type="personal_api_key", resource_id=str(row.id), commit=False)
        db.commit()
    out = _row(row)
    out["message"] = "Key revoked. It no longer works."
    return out


def verify_key(db: Session, scope: TenantScope, raw_key: str) -> PersonalApiKey | None:
    """Return the active key row for a plain key in one tenant, or None."""
    raw = (raw_key or "").strip()
    if not raw.startswith("beacon_"):
        return None
    row = db.scalar(
        select(PersonalApiKey).where(
            PersonalApiKey.key_hash == _hash_key(raw),
            PersonalApiKey.tenant_id == scope.tenant_id,
            PersonalApiKey.status == "ACTIVE",
        )
    )
    if row is None:
        return None
    row.last_used_at = _now()
    db.add(row)
    db.commit()
    return row


def verify_key_for_bearer(db: Session, raw_key: str) -> PersonalApiKey | None:
    """Find the active key row by the plain key alone, or None.

    This is the login check for API requests. The caller brings only the
    key. The row names the tenant and the user, so no tenant is trusted
    from the request. A revoked key is not found. This check does not
    stamp ``last_used_at``: the caller stamps it with :func:`touch_key`
    only after every plan and membership check has passed, so a refused
    downgraded attempt never looks like a successful use.
    """
    raw = (raw_key or "").strip()
    if not raw.startswith("beacon_"):
        return None
    return db.scalar(
        select(PersonalApiKey).where(
            PersonalApiKey.key_hash == _hash_key(raw),
            PersonalApiKey.status == "ACTIVE",
        )
    )


def touch_key(db: Session, row: PersonalApiKey) -> None:
    """Stamp a successful key login. The caller commits."""
    row.last_used_at = _now()
    db.add(row)
    db.flush()
