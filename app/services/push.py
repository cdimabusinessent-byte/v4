"""Web push: subscription storage, VAPID signing and generic wake-up delivery.

Policy (see PWA_APP_INTERFACE_PLAN.md, Phase C):

* the push payload is empty; a wake-up makes the service worker fetch a short,
  generic notification list over the existing cookie session;
* no balance, ticket, credential or strategy detail is ever put in a push
  message or in the notification body;
* subscriptions are bound to user, tenant and session, and are revoked on
  logout or on a 404/410 answer from the push service.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import PushNotification, PushNotificationDelivery, PushSubscription

logger = logging.getLogger("beacon.push")

_PRODUCTION_ENVIRONMENTS = {"production", "live", "prod", "production-live"}
_MAX_MESSAGE = 240
_ALLOWED_SEVERITIES = {"INFO", "WARNING", "CRITICAL"}


def _is_production(settings: Settings) -> bool:
    return settings.environment.lower() in _PRODUCTION_ENVIRONMENTS


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_private_key(settings: Settings) -> ec.EllipticCurvePrivateKey | None:
    pem = settings.push_vapid_private_key.strip()
    if not pem:
        if _is_production(settings):
            raise RuntimeError("Web push needs a VAPID private key in production.")
        return None
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except ValueError as exc:
        raise RuntimeError("PUSH_VAPID_PRIVATE_KEY is not a valid PEM private key.") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise RuntimeError("PUSH_VAPID_PRIVATE_KEY must be an EC P-256 key.")
    return key


_EPHEMERAL_KEY: ec.EllipticCurvePrivateKey | None = None


def _dev_key() -> ec.EllipticCurvePrivateKey:
    """Development only: one in-process key so a real device can opt in locally."""
    global _EPHEMERAL_KEY
    if _EPHEMERAL_KEY is None:
        _EPHEMERAL_KEY = ec.generate_private_key(ec.SECP256R1())
        logger.warning("Web push uses an ephemeral development VAPID key.")
    return _EPHEMERAL_KEY


def public_key(settings: Settings) -> str:
    """The application server key a browser needs to subscribe."""
    configured = settings.push_vapid_public_key.strip()
    if configured:
        return configured
    key = _load_private_key(settings) or _dev_key()
    raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(raw)


def push_ready(settings: Settings) -> bool:
    # Half a key pair cannot sign a request, so treat it as not configured.
    if bool(settings.push_vapid_public_key.strip()) != bool(settings.push_vapid_private_key.strip()):
        return False
    try:
        return bool(public_key(settings))
    except RuntimeError:
        return False


def _vapid_authorization(settings: Settings, endpoint: str) -> str:
    key = _load_private_key(settings) or _dev_key()
    audience = f"{urlsplit(endpoint).scheme}://{urlsplit(endpoint).netloc}"
    header = _b64url(json.dumps({"typ": "JWT", "alg": "ES256"}).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {"aud": audience, "exp": int(time.time()) + 12 * 3600, "sub": settings.push_vapid_subject}
        ).encode("utf-8")
    )
    signature = key.sign(f"{header}.{claims}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(signature)
    raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"vapid t={header}.{claims}.{_b64url(raw)}, k={public_key(settings)}"


def _endpoint_hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def subscribe(db: Session, principal: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Store or refresh one device subscription for the current principal."""
    endpoint = str(payload.get("endpoint") or "").strip()
    keys = payload.get("keys") or {}
    p256dh = str(keys.get("p256dh") or "").strip()
    auth_secret = str(keys.get("auth") or "").strip()
    if urlsplit(endpoint).scheme != "https" or not p256dh or not auth_secret:
        raise ValueError("A push subscription needs an https endpoint and both keys.")
    device_label = str(payload.get("device_label") or "").strip()[:120] or None
    digest = _endpoint_hash(endpoint)
    row = db.scalars(select(PushSubscription).where(PushSubscription.endpoint_hash == digest)).first()
    now = datetime.now(UTC)
    if row is None:
        row = PushSubscription(
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            session_id=getattr(principal, "session_id", None),
            endpoint=endpoint,
            endpoint_hash=digest,
            p256dh=p256dh,
            auth_secret=auth_secret,
            device_label=device_label,
            created_at=now,
            last_seen_at=now,
        )
        db.add(row)
    else:
        # The endpoint belongs to this browser; move it to the current session.
        row.tenant_id = principal.tenant_id
        row.user_id = principal.user_id
        row.session_id = getattr(principal, "session_id", None)
        row.p256dh = p256dh
        row.auth_secret = auth_secret
        row.device_label = device_label or row.device_label
        row.last_seen_at = now
        row.revoked_at = None
    db.commit()
    return {"endpoint_hash": digest, "device_label": row.device_label}


def revoke(db: Session, principal: Any, endpoint: str | None = None) -> int:
    statement = select(PushSubscription).where(
        PushSubscription.tenant_id == principal.tenant_id,
        PushSubscription.user_id == principal.user_id,
        PushSubscription.revoked_at.is_(None),
    )
    if endpoint:
        statement = statement.where(PushSubscription.endpoint_hash == _endpoint_hash(endpoint))
    rows = db.scalars(statement).all()
    now = datetime.now(UTC)
    for row in rows:
        row.revoked_at = now
    db.commit()
    return len(rows)


def revoke_for_session(db: Session, session_id: int | None) -> int:
    if not session_id:
        return 0
    rows = db.scalars(
        select(PushSubscription).where(
            PushSubscription.session_id == session_id,
            PushSubscription.revoked_at.is_(None),
        )
    ).all()
    now = datetime.now(UTC)
    for row in rows:
        row.revoked_at = now
    db.commit()
    return len(rows)


def queue(
    db: Session,
    *,
    tenant_id: str,
    user_id: int | None,
    category: str,
    severity: str,
    message: str,
    url_path: str,
) -> PushNotification:
    """Queue a short, generic notification. Callers must not pass private values."""
    severity = severity.upper()
    item = PushNotification(
        tenant_id=tenant_id,
        user_id=user_id,
        category=category[:40],
        severity=severity if severity in _ALLOWED_SEVERITIES else "INFO",
        message=message[:_MAX_MESSAGE],
        url_path=url_path if url_path.startswith("/") and not url_path.startswith("//") else "/",
        created_at=datetime.now(UTC),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _active_subscriptions(db: Session, tenant_id: str, user_id: int) -> list[PushSubscription]:
    return list(
        db.scalars(
            select(PushSubscription).where(
                PushSubscription.tenant_id == tenant_id,
                PushSubscription.user_id == user_id,
                PushSubscription.revoked_at.is_(None),
            )
        ).all()
    )


def dispatch(db: Session, settings: Settings, *, tenant_id: str, user_id: int) -> dict[str, int]:
    """Send one empty wake-up to every live device of this user."""
    sent = 0
    failed = 0
    for row in _active_subscriptions(db, tenant_id, user_id):
        try:
            response = httpx.post(
                row.endpoint,
                headers={
                    "Authorization": _vapid_authorization(settings, row.endpoint),
                    "TTL": "300",
                    "Urgency": "normal",
                },
                timeout=5.0,
            )
        except httpx.HTTPError as exc:
            logger.warning("Push wake-up failed: %s", type(exc).__name__)
            failed += 1
            continue
        if response.status_code in {404, 410}:
            logger.info("push subscription revoked by service: endpoint=%s status=%s", row.endpoint_hash, response.status_code)
            row.revoked_at = datetime.now(UTC)
            failed += 1
            continue
        if response.status_code >= 400:
            logger.warning("Push service answered %s", response.status_code)
            failed += 1
            continue
        row.last_seen_at = datetime.now(UTC)
        sent += 1
    db.commit()
    logger.info("push dispatch: tenant=%s user=%s sent=%d failed=%d", tenant_id, user_id, sent, failed)
    return {"sent": sent, "failed": failed}


def dispatch_for_user(
    settings: Settings,
    *,
    tenant_id: str,
    user_id: int,
    session_factory: Callable[[], Session],
) -> None:
    """Background entry point: open a fresh session, send, then close it."""
    db = session_factory()
    try:
        dispatch(db, settings, tenant_id=tenant_id, user_id=user_id)
    except Exception:  # noqa: BLE001 - a failed alert must not break the response
        logger.exception("Push dispatch failed")
    finally:
        db.close()


def pending(db: Session, principal: Any) -> list[dict[str, Any]]:
    """Undelivered notifications for this user, recorded per user so broadcasts land once each."""
    candidates = db.scalars(
        select(PushNotification)
        .where(
            PushNotification.tenant_id == principal.tenant_id,
            (PushNotification.user_id.is_(None)) | (PushNotification.user_id == principal.user_id),
        )
        .order_by(PushNotification.created_at.desc())
        .limit(5)
    ).all()
    delivered_ids = {
        row[0]
        for row in db.execute(
            select(PushNotificationDelivery.notification_id).where(
                PushNotificationDelivery.tenant_id == principal.tenant_id,
                PushNotificationDelivery.user_id == principal.user_id,
            )
        ).all()
    }
    now = datetime.now(UTC)
    items = []
    for row in candidates:
        if row.id in delivered_ids:
            continue
        db.add(
            PushNotificationDelivery(
                tenant_id=principal.tenant_id,
                notification_id=row.id,
                user_id=principal.user_id,
                delivered_at=now,
            )
        )
        items.append(
            {
                "id": row.id,
                "category": row.category,
                "severity": row.severity,
                "message": row.message,
                "url": row.url_path,
                "created_at": row.created_at.isoformat(),
            }
        )
    if items:
        db.commit()
    return items


__all__ = [
    "dispatch",
    "dispatch_for_user",
    "pending",
    "public_key",
    "push_ready",
    "queue",
    "revoke",
    "revoke_for_session",
    "subscribe",
]
