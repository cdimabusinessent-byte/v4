"""User-created alert rules for one tenant (price, signal, event)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from app.models import AlertRule
from app.services.notifications import notify
from app.services.tenancy import TenantScope

ALERT_TYPES = ("price", "signal", "event")
CHANNELS = ("in_app", "push", "email")
DEFAULT_COOLDOWN_MINUTES = 60


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _expired(rule: AlertRule, now: datetime) -> bool:
    expires = _aware(rule.expires_at)
    return bool(expires is not None and expires <= now)


def _clean_channels(channels: list[str] | None, default: list[str] | None = None) -> list[str]:
    fallback = default or ["in_app"]
    raw = channels if channels is not None else fallback
    cleaned = [str(item).strip().lower() for item in raw if str(item).strip().lower() in CHANNELS]
    return cleaned or ["in_app"]


def _row(rule: AlertRule) -> dict[str, Any]:
    try:
        condition = json.loads(rule.condition_json or "{}")
    except (TypeError, ValueError):
        condition = {}
    try:
        channels = json.loads(rule.channels_json or "[]")
    except (TypeError, ValueError):
        channels = []
    return {
        "id": rule.id,
        "name": rule.name,
        "alert_type": rule.alert_type,
        "symbol": rule.symbol,
        "condition": condition,
        "channels": channels,
        "enabled": bool(rule.enabled),
        "cooldown_minutes": int(rule.cooldown_minutes or DEFAULT_COOLDOWN_MINUTES),
        "last_triggered_at": _aware(rule.last_triggered_at).isoformat() if rule.last_triggered_at else None,
        "expires_at": _aware(rule.expires_at).isoformat() if rule.expires_at else None,
        "created_at": _aware(rule.created_at).isoformat() if rule.created_at else None,
        "updated_at": _aware(rule.updated_at).isoformat() if rule.updated_at else None,
    }


def list_rules(db: Session, scope: TenantScope) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(AlertRule)
        .where(AlertRule.tenant_id == scope.tenant_id)
        .order_by(AlertRule.created_at.desc(), AlertRule.id.desc())
    ).all()
    return [_row(row) for row in rows]


def create_rule(
    db: Session,
    scope: TenantScope,
    *,
    name: str,
    alert_type: str,
    symbol: str | None = None,
    condition: dict[str, Any] | None = None,
    channels: list[str] | None = None,
    enabled: bool = True,
    cooldown_minutes: int | None = None,
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    kind = str(alert_type or "").strip().lower()
    if kind not in ALERT_TYPES:
        raise ValueError(f"Unknown alert type: {alert_type}")
    rule = AlertRule(
        tenant_id=scope.tenant_id,
        name=str(name or "").strip()[:120] or "Alert",
        alert_type=kind,
        symbol=(str(symbol).strip().upper() if symbol else None),
        condition_json=json.dumps(condition or {}, default=str),
        channels_json=json.dumps(_clean_channels(channels)),
        enabled=bool(enabled),
        cooldown_minutes=int(cooldown_minutes) if cooldown_minutes is not None else DEFAULT_COOLDOWN_MINUTES,
        expires_at=expires_at,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _row(rule)


def update_rule(
    db: Session,
    scope: TenantScope,
    rule_id: int,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    condition: dict[str, Any] | None = None,
    channels: list[str] | None = None,
    cooldown_minutes: int | None = None,
    expires_at: datetime | None = None,
    clear_expiry: bool = False,
) -> dict[str, Any] | None:
    rule = db.scalar(
        select(AlertRule).where(
            AlertRule.id == rule_id, AlertRule.tenant_id == scope.tenant_id
        )
    )
    if rule is None:
        return None
    if name is not None:
        rule.name = str(name).strip()[:120] or rule.name
    if enabled is not None:
        rule.enabled = bool(enabled)
    if condition is not None:
        rule.condition_json = json.dumps(condition, default=str)
    if channels is not None:
        rule.channels_json = json.dumps(_clean_channels(channels))
    if cooldown_minutes is not None:
        try:
            rule.cooldown_minutes = max(1, int(cooldown_minutes))
        except (TypeError, ValueError):
            pass
    if clear_expiry:
        rule.expires_at = None
    elif expires_at is not None:
        rule.expires_at = expires_at
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _row(rule)


def delete_rule(db: Session, scope: TenantScope, rule_id: int) -> bool:
    rule = db.scalar(
        select(AlertRule).where(
            AlertRule.id == rule_id, AlertRule.tenant_id == scope.tenant_id
        )
    )
    if rule is None:
        return False
    db.delete(rule)
    db.commit()
    return True


def _cooldown_ok(rule: AlertRule, now: datetime) -> bool:
    last = _aware(rule.last_triggered_at)
    if last is None:
        return True
    cooldown = int(rule.cooldown_minutes or DEFAULT_COOLDOWN_MINUTES) * 60
    return (now - last).total_seconds() >= cooldown


def _mark_triggered(rule: AlertRule, now: datetime, db: Session) -> None:
    rule.last_triggered_at = now
    db.add(rule)


def _load_condition(rule: AlertRule) -> dict[str, Any]:
    try:
        return json.loads(rule.condition_json or "{}")
    except (TypeError, ValueError):
        return {}


def check_price_rules(
    db: Session, scope: TenantScope, symbol: str, price: float
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    symbol = str(symbol or "").strip().upper()
    rows = db.scalars(
        select(AlertRule).where(
            AlertRule.tenant_id == scope.tenant_id,
            AlertRule.alert_type == "price",
            AlertRule.enabled.is_(True),
        )
    ).all()
    triggered: list[dict[str, Any]] = []
    for rule in rows:
        if _expired(rule, now) or (rule.symbol and rule.symbol != symbol):
            continue
        condition = _load_condition(rule)
        operator = str(condition.get("operator", "above")).lower()
        threshold = condition.get("threshold")
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            continue
        fired = (
            (operator == "above" and price >= threshold)
            or (operator == "below" and price <= threshold)
            or (operator == "equals" and abs(price - threshold) < 1e-9)
        )
        if not fired or not _cooldown_ok(rule, now):
            continue
        notify(
            db,
            scope.tenant_id,
            f"{rule.name}: {symbol} price alert",
            f"{symbol} is at {price}, threshold {threshold} ({operator}).",
            kind="PRICE_ALERT",
        )
        _mark_triggered(rule, now, db)
        db.commit()
        triggered.append(_row(rule))
    return triggered


def check_signal_rules(
    db: Session,
    scope: TenantScope,
    symbol: str,
    direction: str,
    confidence: float,
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    symbol = str(symbol or "").strip().upper()
    direction = str(direction or "").strip().upper()
    rows = db.scalars(
        select(AlertRule).where(
            AlertRule.tenant_id == scope.tenant_id,
            AlertRule.alert_type == "signal",
            AlertRule.enabled.is_(True),
        )
    ).all()
    triggered: list[dict[str, Any]] = []
    for rule in rows:
        if _expired(rule, now) or (rule.symbol and rule.symbol != symbol):
            continue
        condition = _load_condition(rule)
        wanted_direction = str(condition.get("direction", "")).strip().upper()
        if wanted_direction and wanted_direction != direction:
            continue
        min_confidence = condition.get("min_confidence")
        if min_confidence is not None:
            try:
                if float(confidence) < float(min_confidence):
                    continue
            except (TypeError, ValueError):
                pass
        if not _cooldown_ok(rule, now):
            continue
        notify(
            db,
            scope.tenant_id,
            f"{rule.name}: {symbol} signal alert",
            f"{symbol} signal {direction} (confidence {confidence}).",
            kind="SIGNAL_ALERT",
        )
        _mark_triggered(rule, now, db)
        db.commit()
        triggered.append(_row(rule))
    return triggered


def trigger_event_rules(
    db: Session,
    scope: TenantScope,
    event_type: str,
    title: str,
    body: str,
) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    event_type = str(event_type or "").strip().lower()
    rows = db.scalars(
        select(AlertRule).where(
            AlertRule.tenant_id == scope.tenant_id,
            AlertRule.alert_type == "event",
            AlertRule.enabled.is_(True),
        )
    ).all()
    triggered: list[dict[str, Any]] = []
    for rule in rows:
        if _expired(rule, now):
            continue
        condition = _load_condition(rule)
        wanted = str(condition.get("event_type", "")).strip().lower()
        if wanted and wanted != event_type:
            continue
        if not _cooldown_ok(rule, now):
            continue
        notify(db, scope.tenant_id, title or rule.name, body, kind="EVENT_ALERT")
        _mark_triggered(rule, now, db)
        db.commit()
        triggered.append(_row(rule))
    return triggered


def _distinct_tenants(db: Session, alert_type: str) -> list[str]:
    return [
        str(row[0])
        for row in db.execute(
            select(distinct(AlertRule.tenant_id)).where(
                AlertRule.alert_type == alert_type, AlertRule.enabled.is_(True)
            )
        ).all()
        if row[0]
    ]


def check_price_rules_all_tenants(db: Session, symbol: str, price: float) -> None:
    for tenant_id in _distinct_tenants(db, "price"):
        try:
            check_price_rules(db, TenantScope(tenant_id=tenant_id), symbol, price)
        except Exception:
            continue


def check_signal_rules_all_tenants(db: Session, symbol: str, direction: str, confidence: float) -> None:
    for tenant_id in _distinct_tenants(db, "signal"):
        try:
            check_signal_rules(db, TenantScope(tenant_id=tenant_id), symbol, direction, confidence)
        except Exception:
            continue


def trigger_event_rules_all_tenants(db: Session, event_type: str, title: str, body: str) -> None:
    for tenant_id in _distinct_tenants(db, "event"):
        try:
            trigger_event_rules(db, TenantScope(tenant_id=tenant_id), event_type, title, body)
        except Exception:
            continue
