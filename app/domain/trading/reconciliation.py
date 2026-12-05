"""Broker state reconciliation logic."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import BrokerFillJournal, BrokerPositionJournal, Trade


class ReconciliationService:
    def __init__(self, settings: Settings, mt5_client: Any, binance_client: Any, trading_service: Any = None):
        self.settings = settings
        self.mt5 = mt5_client
        self.binance = binance_client
        self._trading_service = trading_service

    def _get_trading_service(self) -> Any:
        if self._trading_service is None:
            raise RuntimeError("ReconciliationService requires trading_service for callbacks")
        return self._trading_service

    async def _get_authoritative_live_position_quantity(self, execution_symbol: str):
        return await self._get_trading_service()._get_authoritative_live_position_quantity(execution_symbol)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)

    async def reconcile_broker_state(self, db: Session) -> dict[str, Any]:
        if not self.settings.can_place_live_orders:
            return {"status": "skipped", "reason": "live-orders-disabled"}

        if self.settings.effective_execution_provider == "mt5":
            fills = await self.mt5.get_fills()
            open_orders = await self.mt5.get_open_orders()
            positions = await self.mt5.get_positions()
            provider = "mt5"
        else:
            fills = await self.binance.get_fills()
            open_orders = await self.binance.get_open_orders()
            positions = []
            provider = "binance"

        self._update_trade_reconciliation_status(db, fills, open_orders)
        self._record_broker_fills(db, provider, fills)
        self._record_broker_positions(db, provider, positions)

        return {
            "status": "completed",
            "provider": provider,
            "fills_processed": len(fills),
            "open_orders": len(open_orders),
            "positions": len(positions),
        }

    def _update_trade_reconciliation_status(self, db: Session, fills: list[dict[str, Any]], open_orders: list[dict[str, Any]]) -> None:
        fill_ids = {str(item.get("orderId") or item.get("order") or item.get("ticket") or item.get("id") or "") for item in fills if (item.get("orderId") or item.get("order") or item.get("ticket") or item.get("id"))}
        open_ids = {str(item.get("orderId") or item.get("order") or item.get("ticket") or "") for item in open_orders if (item.get("orderId") or item.get("order") or item.get("ticket"))}

        trades = list(db.scalars(select(Trade).where(Trade.exchange_order_id.is_not(None), Trade.reconciliation_status == "PENDING").order_by(desc(Trade.created_at)).limit(200)))
        for trade in trades:
            order_id = str(trade.exchange_order_id or "")
            if order_id in fill_ids:
                trade.reconciliation_status = "MATCHED"
            elif order_id in open_ids:
                trade.reconciliation_status = "OPEN"
            else:
                trade.reconciliation_status = "UNMATCHED"
            db.add(trade)
        db.commit()

    def _record_broker_fills(self, db: Session, provider: str, fills: list[dict[str, Any]]) -> None:
        for fill in fills:
            row = BrokerFillJournal(provider=provider, execution_symbol=fill.get("symbol", ""), side=fill.get("side", ""), quantity=float(fill.get("qty", fill.get("quantity", 0))), price=float(fill.get("price", 0)), fee=float(fill.get("commission", fill.get("fee", 0))), raw_payload=json.dumps(fill, default=str))
            db.add(row)
        db.commit()

    def _record_broker_positions(self, db: Session, provider: str, positions: list[dict[str, Any]]) -> None:
        for pos in positions:
            row = BrokerPositionJournal(provider=provider, execution_symbol=pos.get("symbol", ""), quantity=float(pos.get("volume", pos.get("quantity", 0))), raw_payload=json.dumps(pos, default=str))
            db.add(row)
        db.commit()

    async def hydrate_authoritative_state(self, db: Session) -> dict[str, Any]:
        if not self.settings.can_place_live_orders:
            return {"status": "skipped", "reason": "live-orders-disabled"}
        return await self.reconcile_broker_state(db)