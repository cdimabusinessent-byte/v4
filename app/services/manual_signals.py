"""Manual external signal preview and BUY gate.

The gate is deterministic and server-side. It never trusts the browser for
lot size, risk, price or expiry. Live sending stays behind the global flag and
the tenant opt-in.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models import (
    AccountRiskLedger,
    ExecutionRequest,
    ExternalSignalTicket,
    MarketCandleCache,
    PositionManagementState,
    TenantRuntimeState,
)
from app.services.external_signals import preview_ticket
from app.services.risk_controls import EmergencyStopService
from app.services.tenancy import TenantScope, set_database_tenant


def _effective_settings(db: Session, scope: TenantScope, settings: Any) -> Any:
    """Apply tenant risk defaults (advanced plans) to a settings copy."""
    try:
        from app.services.risk_overrides import RiskOverrideService

        return RiskOverrideService().get_effective_tenant_risk_settings(db, scope, settings)
    except Exception:
        return settings



def latest_cache_price(db: Session, symbol: str) -> tuple[float | None, datetime | None]:
    row = db.scalar(
        select(MarketCandleCache)
        .where(MarketCandleCache.symbol == str(symbol)[:40])
        .order_by(desc(MarketCandleCache.as_of))
        .limit(1)
    )
    if row is None:
        return None, None
    try:
        bars = json.loads(row.payload_json or "[]")
        if bars and isinstance(bars[-1], (list, tuple)) and len(bars[-1]) >= 5:
            return float(bars[-1][4]), row.as_of
    except Exception:
        return None, row.as_of
    return None, row.as_of


def tenant_equity(db: Session, scope: TenantScope) -> float | None:
    set_database_tenant(db, scope.tenant_id)
    rows = db.scalars(
        select(AccountRiskLedger).where(AccountRiskLedger.tenant_id == scope.tenant_id)
    ).all()
    values = [float(row.current_equity or 0.0) for row in rows if float(row.current_equity or 0.0) > 0]
    return sum(values) if values else None


def build_preview(
    db: Session,
    settings: Any,
    scope: TenantScope,
    fields: dict[str, Any],
    *,
    equity: float | None = None,
    entry_price: float | None = None,
) -> dict[str, Any]:
    price = entry_price
    if price is None:
        parsed_symbol = str(fields.get("symbol") or "").strip()
        if parsed_symbol:
            price, _ = latest_cache_price(db, parsed_symbol)
        if price is None and fields.get("reference_price") not in (None, ""):
            price = float(fields["reference_price"])
    settings = _effective_settings(db, scope, settings)
    used_equity = equity if equity is not None else tenant_equity(db, scope)
    live = bool(getattr(settings, "can_place_live_orders", False))
    preview = preview_ticket(
        fields,
        equity=used_equity,
        entry_price=price,
        allowed_symbols=list(getattr(settings, "effective_mt5_symbols", []) or []),
        live=live,
        default_risk_pct=float(getattr(settings, "manual_signal_default_risk_pct", 0.5)),
        max_risk_pct=min(1.0, float(getattr(settings, "risk_max_per_trade_pct", 1.0) or 1.0)),
        default_ttl_minutes=int(getattr(settings, "manual_signal_ticket_ttl_minutes", 5)),
        max_ttl_minutes=30,
        max_lot=float(getattr(settings, "manual_signal_max_lots", 1.0) or 1.0),
        max_position_size_quote=float(getattr(settings, "risk_max_position_size_quote", 0.0) or 0.0),
    )
    if not getattr(settings, "manual_signal_execution_enabled", False):
        preview["warnings"].append("Manual signal execution is disabled by the server flag.")
    return preview


def manual_buy_gate_errors(
    db: Session,
    settings: Any,
    scope: TenantScope,
    ticket: ExternalSignalTicket,
    quote_price: float,
    *,
    now: datetime | None = None,
) -> list[str]:
    set_database_tenant(db, scope.tenant_id)
    settings = _effective_settings(db, scope, settings)
    moment = now or datetime.now(UTC)
    errors: list[str] = []
    if not bool(getattr(settings, "manual_signal_execution_enabled", False)):
        errors.append("Manual signal execution is disabled.")
    state = db.get(TenantRuntimeState, scope.tenant_id)
    if state is None or not bool(getattr(state, "manual_signal_enabled", False)):
        errors.append("This workspace has not opt in to manual signal tickets.")
    if state is not None and bool(state.emergency_halt_enabled):
        errors.append("Risk block: tenant runtime emergency halt is active.")
    if ticket.status != "DRAFT":
        errors.append("Ticket is not a draft.")
    if ticket.side != "BUY":
        errors.append("Only BUY tickets are supported in version 1.")
    if ticket.order_type != "MARKET":
        errors.append("Only market tickets are supported in version 1.")
    if ticket.expires_at is not None:
        expires = ticket.expires_at if ticket.expires_at.tzinfo else ticket.expires_at.replace(tzinfo=UTC)
        if moment > expires:
            errors.append("Ticket has expired. Create a new preview.")
    if float(ticket.lot_size or 0) <= 0:
        errors.append("Ticket has no valid lot size. Preview it again.")
    if ticket.stop_loss is None or ticket.take_profit is None:
        errors.append("Stop loss and take profit are required.")
    quote = float(quote_price or 0)
    if quote <= 0:
        errors.append("A fresh quote is required.")
    else:
        if ticket.stop_loss is not None and quote <= float(ticket.stop_loss):
            errors.append("Current price is at or below the stop loss.")
        if ticket.take_profit is not None and quote >= float(ticket.take_profit):
            errors.append("Current price is at or above the take profit.")
        if ticket.reference_price and float(ticket.reference_price) > 0:
            drift = abs(quote - float(ticket.reference_price)) / float(ticket.reference_price) * 100.0
            if drift > float(getattr(settings, "manual_signal_max_drift_pct", 0.10)):
                errors.append(f"Price moved {drift:.2f}% from the reference price. Preview a new ticket.")
        if ticket.stop_loss is not None and ticket.lot_size:
            stop_distance = quote - float(ticket.stop_loss)
            risk_now = stop_distance * 100000.0 * float(ticket.lot_size)
            if ticket.risk_amount is not None and risk_now > float(ticket.risk_amount) + 0.01:
                errors.append("Risk in money is now above the confirmed amount. Preview a new ticket.")
            if float(getattr(settings, "risk_max_position_size_quote", 0.0) or 0.0) > 0:
                notional = quote * 100000.0 * float(ticket.lot_size)
                if notional > float(settings.risk_max_position_size_quote):
                    errors.append("Ticket notional is above the position size cap.")
    emergency = EmergencyStopService().entry_block_reason(db, "BUY", scope)
    if emergency:
        errors.append(emergency)
    open_position = db.scalar(
        select(PositionManagementState).where(
            PositionManagementState.tenant_id == scope.tenant_id,
            PositionManagementState.execution_symbol == ticket.symbol,
            PositionManagementState.stage != "CLOSED",
        )
    )
    if open_position is not None:
        errors.append("Close the open position on this symbol first.")
    pending = db.scalar(
        select(ExecutionRequest).where(
            ExecutionRequest.tenant_id == scope.tenant_id,
            ExecutionRequest.execution_symbol == ticket.symbol,
            ExecutionRequest.status.in_(["PENDING", "QUEUED"]),
        )
    )
    if pending is not None:
        errors.append("A pending execution request exists for this symbol.")
    if bool(getattr(settings, "can_place_live_orders", False)) and not bool(getattr(settings, "live_trading_enabled", False)):
        errors.append("Live trading is not armed.")
    return errors
