"""
Order execution logic for BUY/SELL operations.

Handles both Binance and MT5 execution paths, idempotency key management,
and execution request registration/completion.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExecutionRequest, Trade
from app.services.binance import SymbolRules, decimal_to_string, round_step_size
from app.services.mt5_execution import Mt5ExecutionService
from app.services.trade_accounting import TradeAccountingService

from .snapshots import ExecutionBlockedError, MarketSnapshot, trade_to_dict


class ExecutionService:
    def __init__(
        self,
        settings: Settings,
        mt5_execution: Mt5ExecutionService,
        binance_client: Any,
        mt5_client: Any,
    ):
        self.settings = settings
        self.mt5_execution = mt5_execution
        self.binance = binance_client
        self.mt5 = mt5_client

    def _build_idempotency_key(self, snapshot: MarketSnapshot, action: str, request_id: str | None = None) -> str:
        base = f"{snapshot.signal_symbol}|{snapshot.execution_symbol}|{action}|{snapshot.latest_price:.8f}"
        if request_id:
            base += f"|{request_id}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:64]

    def _build_client_order_id(self, idempotency_key: str, action: str) -> str:
        digest = hashlib.sha256(f"{idempotency_key}{action}".encode("utf-8")).hexdigest()[:22]
        return f"v2-{action.lower()}-{digest}"

    def _current_execution_account_scope(self) -> str:
        if self.settings.effective_execution_provider == "mt5":
            return f"mt5:{self.settings.mt5_runtime_owner_id or 'local'}"
        return f"binance:{self.settings.binance_api_key[:8] if self.settings.binance_api_key else 'none'}"

    def _register_execution_request(self, db: Session, snapshot: MarketSnapshot, action: str, account_scope: str, idempotency_key: str, client_order_id: str) -> ExecutionRequest:
        existing = db.scalar(select(ExecutionRequest).where(ExecutionRequest.account_scope == account_scope, ExecutionRequest.idempotency_key == idempotency_key))
        if existing is not None:
            raise ExecutionBlockedError(f"Execution block: duplicate idempotency key already recorded with status {existing.status}.")
        request = ExecutionRequest(account_scope=account_scope, idempotency_key=idempotency_key, client_order_id=client_order_id, signal_symbol=snapshot.signal_symbol, execution_symbol=snapshot.execution_symbol, action=action, status="PENDING")
        db.add(request)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ExecutionBlockedError("Execution block: duplicate idempotency key already recorded.") from exc
        db.refresh(request)
        return request

    def _complete_execution_request(self, db: Session, request: ExecutionRequest, status: str, broker_order_id: str | None = None, error: str | None = None) -> None:
        request.status = status
        request.broker_order_id = broker_order_id
        request.error = error[:255] if error else None
        request.completed_at = datetime.now(UTC)
        db.add(request)
        db.commit()
        db.refresh(request)

    def _strategy_note(self, snapshot: MarketSnapshot) -> str:
        return ", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"

    def _strategy_weights_json(self, snapshot: MarketSnapshot) -> str:
        return json.dumps(snapshot.strategy_weights or {}, default=str)

    def _extract_free_balance(self, account: dict[str, Any], asset: str) -> Decimal:
        for balance in account.get("balances", []):
            if balance["asset"] == asset:
                return Decimal(str(balance.get("free", "0")))
        return Decimal("0")

    def _resolve_trade_outcome_label(self, realized_pnl: float | None) -> str:
        if realized_pnl is None: return "OPEN"
        if realized_pnl > 0: return "PROFIT"
        if realized_pnl < 0: return "LOSS"
        return "BREAKEVEN"

    async def _resolve_mt5_lot_volume(self, db: Session, snapshot: MarketSnapshot) -> Decimal:
        raise NotImplementedError("Must be implemented by TradingService")

    async def _resolve_capped_quote_amount(self, db: Session, snapshot: MarketSnapshot) -> Decimal:
        raise NotImplementedError("Must be implemented by TradingService")

    async def _resolve_mt5_long_position_to_close(self, execution_symbol: str) -> dict[str, Any]:
        raise NotImplementedError("Must be implemented by TradingService")

    async def _estimate_equity(self, db: Session, snapshot: MarketSnapshot) -> float:
        raise NotImplementedError("Must be implemented by TradingService")

    def _estimate_realized_pnl_for_sell(self, db: Session, signal_symbol: str, execution_symbol: str, sell_quantity: float, sell_quote_amount: float, sell_fee_amount: float) -> tuple[float | None, float | None]:
        return TradeAccountingService.realized_pnl_for_sell(db, signal_symbol=signal_symbol, execution_symbol=execution_symbol, sell_quantity=sell_quantity, sell_quote_amount=sell_quote_amount, sell_fee_amount=sell_fee_amount)