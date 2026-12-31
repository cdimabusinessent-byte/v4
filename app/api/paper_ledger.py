"""Paper ledger HTTP endpoints."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.services.paper_ledger import PaperLedgerError, PaperLedgerService
from app.services.paper_share import PaperShareService
from app.services.tenancy import CurrentPrincipal


class CreateAccountRequest(BaseModel):
    strategy_config_id: int
    label: str | None = None
    initial_balance: float = 10000.0
    leverage: int = 100
    currency: str = "USD"


class EntryRequest(BaseModel):
    kind: str
    amount: float
    note: str | None = None
    tags: str | None = None


class EntryUpdateRequest(BaseModel):
    note: str | None = None
    tags: str | None = None


class ResetRequest(BaseModel):
    initial_balance: float | None = None


def _error(exc: PaperLedgerError) -> HTTPException:
    message = str(exc)
    if "not found" in message.casefold():
        return HTTPException(status_code=404, detail=message)
    return HTTPException(status_code=400, detail=message)


def build_paper_ledger_router(
    *,
    operator_dependency: Callable[..., Any],
    write_dependency: Callable[..., Any],
    database_dependency: Callable[..., Any],
    service_dependency: Callable[..., Any],
    trading_dependency: Callable[..., Any] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/paper-ledger", tags=["paper-ledger"])

    @router.get("/accounts")
    async def list_accounts(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        return {"accounts": service.list_accounts(db, principal.scope)}

    @router.post("/accounts")
    async def create_account(
        payload: CreateAccountRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            account = service.create_account(
                db,
                principal.scope,
                strategy_config_id=payload.strategy_config_id,
                label=payload.label,
                initial_balance=payload.initial_balance,
                leverage=payload.leverage,
                currency=payload.currency,
            )
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"account": account}

    @router.get("/accounts/{account_id}")
    async def get_account(
        account_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            account = service.get_account(db, principal.scope, account_id)
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"account": service.serialize_account(account)}

    @router.get("/accounts/{account_id}/entries")
    async def list_entries(
        account_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            entries = service.list_entries(db, principal.scope, account_id)
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"entries": entries}

    @router.post("/accounts/{account_id}/entries")
    async def post_entry(
        account_id: int,
        payload: EntryRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            entry = service.post_entry(
                db,
                principal.scope,
                account_id,
                kind=payload.kind,
                amount=payload.amount,
                note=payload.note,
                tags=payload.tags,
            )
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"entry": entry}

    @router.patch("/accounts/{account_id}/entries/{entry_id}")
    async def update_entry(
        account_id: int,
        entry_id: int,
        payload: EntryUpdateRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        fields = payload.model_dump(exclude_unset=True)
        try:
            entry = service.update_entry(
                db,
                principal.scope,
                account_id,
                entry_id,
                note=fields.get("note"),
                tags=fields.get("tags"),
            )
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"entry": entry}

    @router.get("/accounts/{account_id}/journal")
    async def journal(
        account_id: int,
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            return service.journal_summary(db, principal.scope, account_id)
        except PaperLedgerError as exc:
            raise _error(exc) from exc

    @router.post("/accounts/{account_id}/reset")
    async def reset_account(
        account_id: int,
        payload: ResetRequest,
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
    ) -> dict[str, Any]:
        try:
            account = service.reset_account(
                db,
                principal.scope,
                account_id,
                initial_balance=payload.initial_balance,
            )
        except PaperLedgerError as exc:
            raise _error(exc) from exc
        return {"account": account}

    @router.get("/share-link")
    async def get_share_link(
        principal: CurrentPrincipal = Depends(operator_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"share_link": PaperShareService().get_active(db, principal.scope)}

    @router.post("/share-link")
    async def create_share_link(
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"share_link": PaperShareService().create_or_rotate(db, principal.scope)}

    @router.delete("/share-link")
    async def revoke_share_link(
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
    ) -> dict[str, Any]:
        return {"share_link": PaperShareService().revoke(db, principal.scope)}

    @router.post("/accounts/{account_id}/close")
    async def close_position(
        account_id: int,
        symbol: str = "EURUSDz",
        principal: CurrentPrincipal = Depends(write_dependency),
        db: Session = Depends(database_dependency),
        service: PaperLedgerService = Depends(service_dependency),
        trading: Any = Depends(trading_dependency) if trading_dependency else None,
    ) -> dict[str, Any]:
        if trading is None:
            raise HTTPException(status_code=503, detail="Trading service unavailable.")
        scope = principal.scope
        result = await trading.close_paper_position(db, scope, account_id, symbol)
        return {"result": result}

    return router
