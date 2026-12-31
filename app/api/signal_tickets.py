"""External signal ticket routes (version 1 paper and guarded live BUY flow)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExternalSignalTicket, TenantRuntimeState, Trade
from app.services.external_signals import parse_signal_text
from app.services.manual_signals import build_preview, latest_cache_price, manual_buy_gate_errors
from app.services.tenancy import CurrentPrincipal, record_tenant_audit, set_database_tenant


def _serialize(row: ExternalSignalTicket) -> dict[str, Any]:
    return {
        "id": row.id,
        "symbol": row.symbol,
        "side": row.side,
        "order_type": row.order_type,
        "reference_price": row.reference_price,
        "stop_loss": row.stop_loss,
        "take_profit": row.take_profit,
        "risk_pct": row.risk_pct,
        "lot_size": row.lot_size,
        "risk_amount": row.risk_amount,
        "equity_snapshot": row.equity_snapshot,
        "quote_snapshot": row.quote_snapshot,
        "execution_mode": row.execution_mode,
        "source_label": row.source_label,
        "raw_text": row.raw_text,
        "status": row.status,
        "error": row.error,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
    }


def _fields_from_payload(payload: dict[str, Any], settings: Any) -> dict[str, Any]:
    raw_text = str(payload.get("raw_text") or "")
    fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else None
    if fields is None:
        fields = parse_signal_text(raw_text, allowed_symbols=settings.effective_mt5_symbols)
    else:
        fields = dict(fields)
        if not fields.get("raw_text"):
            fields["raw_text"] = raw_text
    return fields


def build_signal_tickets_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/signal-tickets", tags=["signal-tickets"])

    def trading_service_for(request: Request) -> Any:
        if trading_dependency is None:
            return getattr(request.app.state, "trading_service", None)
        try:
            return trading_dependency(request)
        except TypeError:
            return trading_dependency()

    @router.post("/preview")
    async def preview(
        payload: dict[str, Any],
        request: Request,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        fields = _fields_from_payload(payload, settings)
        equity = payload.get("equity")
        entry_price = payload.get("entry_price")
        result = build_preview(
            db,
            settings,
            principal.scope,
            fields,
            equity=float(equity) if equity not in (None, "") else None,
            entry_price=float(entry_price) if entry_price not in (None, "") else None,
        )
        return result

    @router.put("/settings")
    async def update_signal_settings(
        payload: dict[str, Any],
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        state = db.get(TenantRuntimeState, principal.scope.tenant_id)
        if state is None:
            state = TenantRuntimeState(tenant_id=principal.scope.tenant_id)
            db.add(state)
        state.manual_signal_enabled = bool(payload.get("enabled", False))
        db.commit()
        return {"manual_signal_enabled": state.manual_signal_enabled}

    @router.post("/draft")
    async def create_draft(
        payload: dict[str, Any],
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        fields = _fields_from_payload(payload, settings)
        preview = build_preview(db, settings, principal.scope, fields)
        if not preview["valid"]:
            raise HTTPException(status_code=400, detail={"errors": preview["errors"], "warnings": preview["warnings"]})
        normalized = preview["normalized"]
        set_database_tenant(db, principal.scope.tenant_id)
        expires_minutes = int(normalized.get("expiry_minutes") or settings.manual_signal_ticket_ttl_minutes or 5)
        row = ExternalSignalTicket(
            tenant_id=principal.scope.tenant_id,
            symbol=normalized["symbol"],
            side=normalized["side"],
            order_type=normalized["order_type"],
            reference_price=normalized["reference_price"],
            stop_loss=normalized["stop_loss"],
            take_profit=normalized["take_profit"],
            risk_pct=normalized["risk_pct"],
            lot_size=preview["lot_size"],
            risk_amount=preview["risk_amount"],
            equity_snapshot=preview["equity"],
            quote_snapshot=preview["entry_price"],
            source_label=normalized.get("source_label"),
            raw_text=normalized.get("raw_text") or "",
            status="DRAFT",
            expires_at=datetime.now(UTC) + timedelta(minutes=expires_minutes),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        record_tenant_audit(db, principal.scope.tenant_id, "signal_ticket.create", "external_signal_ticket", str(row.id))
        db.commit()
        return {
            "ticket": _serialize(row),
            "warnings": preview["warnings"],
            "valid": True,
            "preview": {
                "lot_size": preview["lot_size"],
                "risk_amount": preview["risk_amount"],
                "notional": preview["notional"],
                "stop_distance": preview["stop_distance"],
            },
        }

    @router.get("")
    async def list_tickets(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        rows = db.scalars(
            select(ExternalSignalTicket)
            .where(ExternalSignalTicket.tenant_id == principal.scope.tenant_id)
            .order_by(ExternalSignalTicket.id.desc())
        ).all()
        return {"tickets": [_serialize(row) for row in rows]}

    @router.get("/{ticket_id}")
    async def get_ticket(
        ticket_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        row = db.scalar(
            select(ExternalSignalTicket).where(
                ExternalSignalTicket.id == ticket_id, ExternalSignalTicket.tenant_id == principal.scope.tenant_id
            )
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Signal ticket not found.")
        return {"ticket": _serialize(row)}

    @router.post("/{ticket_id}/confirm")
    async def confirm_ticket(
        ticket_id: int,
        request: Request,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        scope = principal.scope
        set_database_tenant(db, scope.tenant_id)
        row = db.scalar(
            select(ExternalSignalTicket).where(
                ExternalSignalTicket.id == ticket_id, ExternalSignalTicket.tenant_id == scope.tenant_id
            )
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Signal ticket not found.")
        if not bool(getattr(settings, "manual_signal_execution_enabled", False)):
            raise HTTPException(status_code=403, detail="Manual signal execution is disabled.")
        quote, _ = latest_cache_price(db, row.symbol)
        if quote is None:
            quote = float(row.quote_snapshot or 0)
        errors = manual_buy_gate_errors(db, settings, scope, row, quote)
        if errors:
            row.status = "REJECTED"
            row.error = errors[0][:255]
            db.commit()
            record_tenant_audit(db, scope.tenant_id, "signal_ticket.reject", "external_signal_ticket", str(row.id))
            db.commit()
            raise HTTPException(status_code=400, detail={"errors": errors})
        row.status = "SUBMITTING"
        db.commit()
        live = bool(getattr(settings, "can_place_live_orders", False))
        try:
            if live:
                trading_service = trading_service_for(request)
                if trading_service is None:
                    raise RuntimeError("Trading service is unavailable.")
                order = await trading_service.mt5_execution.place_market_buy(
                    db,
                    row.symbol,
                    Decimal(str(row.lot_size)),
                    stop_loss=row.stop_loss,
                    take_profit=row.take_profit,
                    client_order_id=f"ticket-{row.id}",
                    owner_id=scope.tenant_id,
                    signal_symbol=row.symbol,
                )
                row.execution_mode = "queue" if order.get("is_queued") else "direct"
                row.status = "QUEUED" if order.get("is_queued") else "FILLED"
            else:
                trade = Trade(
                    tenant_id=scope.tenant_id,
                    symbol=row.symbol,
                    execution_symbol=row.symbol,
                    side="BUY",
                    quantity=float(row.lot_size),
                    price=float(quote),
                    quote_amount=float(quote) * float(row.lot_size) * 100000.0,
                    rsi_value=0.0,
                    signal="BUY",
                    status="SIMULATED",
                    intended_price=float(row.reference_price or quote),
                    entry_stop_loss=row.stop_loss,
                    entry_take_profit=row.take_profit,
                    is_dry_run=True,
                    notes="external_signal",
                )
                db.add(trade)
                row.execution_mode = "paper"
                row.status = "SIMULATED"
        except Exception as exc:
            message = str(exc)
            row.status = "UNKNOWN" if "timeout" in message.casefold() or "unknown" in message.casefold() else "REJECTED"
            row.error = message[:255]
            db.commit()
            record_tenant_audit(db, scope.tenant_id, "signal_ticket.fail", "external_signal_ticket", str(row.id))
            db.commit()
            return {"ticket": _serialize(row), "notice": "Ticket could not be completed. Check the ticket status before retrying."}
        row.confirmed_at = datetime.now(UTC)
        db.commit()
        db.refresh(row)
        record_tenant_audit(db, scope.tenant_id, "signal_ticket.confirm", "external_signal_ticket", str(row.id))
        db.commit()
        message = "Paper ticket simulated. No live order was sent." if not live else "Ticket sent to the execution path."
        return {"ticket": _serialize(row), "notice": message}

    @router.delete("/{ticket_id}")
    async def delete_ticket(
        ticket_id: int,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        set_database_tenant(db, principal.scope.tenant_id)
        row = db.scalar(
            select(ExternalSignalTicket).where(
                ExternalSignalTicket.id == ticket_id, ExternalSignalTicket.tenant_id == principal.scope.tenant_id
            )
        )
        if row is None:
            raise HTTPException(status_code=404, detail="Signal ticket not found.")
        db.delete(row)
        db.commit()
        return {"deleted": True}

    return router
