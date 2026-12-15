"""
Order execution logic for BUY/SELL operations.

Handles both Binance and MT5 execution paths, idempotency key management,
and execution request registration/completion.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExecutionRequest, Trade
from app.services.binance import SymbolRules, decimal_to_string, round_step_size
from app.services.mt5_execution import Mt5ExecutionService

from .snapshots import MarketSnapshot


class ExecutionService:
    def __init__(
        self,
        settings: Settings,
        mt5_execution: Mt5ExecutionService,
        binance_client: Any,
        mt5_client: Any,
        strategy_engine: Any,
        ml_service: Any,
        strategy_attribution: Any,
        strategy_calibrator: Any,
        position_management: Any,
        central_risk: Any,
        emergency_stop: Any,
        trading_service: Any = None,  # For callback methods
    ):
        self.settings = settings
        self.mt5_execution = mt5_execution
        self.binance = binance_client
        self.mt5 = mt5_client
        self.strategy_engine = strategy_engine
        self.ml_service = ml_service
        self.strategy_attribution = strategy_attribution
        self.strategy_calibrator = strategy_calibrator
        self.position_management = position_management
        self.central_risk = central_risk
        self.emergency_stop = emergency_stop
        self._trading_service = trading_service

    def _get_trading_service(self) -> Any:
        if self._trading_service is None:
            raise RuntimeError("ExecutionService requires trading_service for callbacks")
        return self._trading_service

    async def _resolve_mt5_long_position_to_close(self, execution_symbol: str) -> dict[str, Any]:
        return await self._get_trading_service()._resolve_mt5_long_position_to_close(execution_symbol)

    async def _resolve_mt5_lot_volume(self, snapshot: MarketSnapshot) -> Decimal:
        return await self._get_trading_service()._resolve_mt5_lot_volume(snapshot)

    async def _estimate_equity(self, snapshot: MarketSnapshot) -> float:
        # TradingService needs no db here, so this helper has no db argument.
        return await self._get_trading_service()._estimate_equity(snapshot)

    # Explicit helpers. Each one calls the same code in TradingService.
    # There is no fallback lookup. A missing method fails at once.

    def _build_idempotency_key(
        self,
        snapshot: MarketSnapshot,
        action: str,
        request_id: str | None = None,
        tenant_id: str = "local",
    ) -> str:
        return self._get_trading_service()._build_idempotency_key(
            snapshot, action, request_id=request_id, tenant_id=tenant_id
        )

    def _build_client_order_id(self, idempotency_key: str, action: str) -> str:
        return self._get_trading_service()._build_client_order_id(idempotency_key, action)

    def _current_execution_account_scope(self) -> str:
        return self._get_trading_service()._current_execution_account_scope()

    def _register_execution_request(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        action: str,
        account_scope: str,
        idempotency_key: str,
        client_order_id: str,
        tenant_id: str = "local",
    ) -> ExecutionRequest:
        return self._get_trading_service()._register_execution_request(
            db,
            snapshot,
            action=action,
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
            tenant_id=tenant_id,
        )

    def _complete_execution_request(
        self,
        db: Session,
        request: ExecutionRequest,
        status: str,
        broker_order_id: str | None = None,
        error: str | None = None,
    ) -> None:
        self._get_trading_service()._complete_execution_request(
            db,
            request,
            status=status,
            broker_order_id=broker_order_id,
            error=error,
        )

    def _strategy_weights_json(self, snapshot: MarketSnapshot) -> str:
        return self._get_trading_service()._strategy_weights_json(snapshot)

    def _estimate_realized_pnl_for_sell(
        self,
        db: Session,
        signal_symbol: str,
        execution_symbol: str,
        sell_quantity: float,
        sell_quote_amount: float,
        sell_fee_amount: float,
        tenant_id: str | None = None,
    ) -> tuple[float | None, float | None]:
        return self._get_trading_service()._estimate_realized_pnl_for_sell(
            db,
            signal_symbol=signal_symbol,
            execution_symbol=execution_symbol,
            sell_quantity=sell_quantity,
            sell_quote_amount=sell_quote_amount,
            sell_fee_amount=sell_fee_amount,
            tenant_id=tenant_id,
        )

    async def _ensure_binance_protection_orders(
        self,
        execution_symbol: str,
        position_quantity: Decimal,
        stop_loss: float | None,
    ) -> str:
        return await self._get_trading_service()._ensure_binance_protection_orders(
            execution_symbol, position_quantity, stop_loss
        )

    async def _record_execution_cost_observation(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        trade: Trade,
    ) -> None:
        await self._get_trading_service()._record_execution_cost_observation(db, snapshot, trade)

    # --- Core execution methods ---

    async def execute_buy(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        tenant_id: str | None = None,
    ) -> Trade:
        tenant_id = tenant_id or "local"
        rules = snapshot.rules
        quote_amount = await self._resolve_buy_quote_amount(snapshot, rules)
        if self.settings.effective_execution_provider != "mt5" and quote_amount < rules.min_notional:
            raise ValueError(
                f"Configured trade amount {quote_amount} is below Binance minimum notional {rules.min_notional}."
            )

        quantity = round_step_size(quote_amount / Decimal(str(snapshot.latest_price)), rules.step_size)
        if self.settings.effective_execution_provider != "mt5" and quantity < rules.min_qty:
            raise ValueError(
                f"Computed quantity {decimal_to_string(quantity)} is below minimum lot size {decimal_to_string(rules.min_qty)}."
            )

        idempotency_key = self._build_idempotency_key(snapshot, "BUY", request_id=request_id)
        client_order_id = self._build_client_order_id(idempotency_key, "BUY")
        account_scope = self._current_execution_account_scope()
        execution_request = self._register_execution_request(
            db,
            snapshot,
            action="BUY",
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
        )
        equity_before = await self._estimate_equity(snapshot)

        try:
            if self.settings.can_place_live_orders:
                if self.settings.effective_execution_provider == "mt5":
                    lot_volume = await self._resolve_mt5_lot_volume(snapshot)
                    order = await self.mt5_execution.place_market_buy(
                        db,
                        snapshot.execution_symbol,
                        lot_volume,
                        stop_loss=snapshot.stop_loss,
                        take_profit=snapshot.take_profit,
                        client_order_id=client_order_id,
                        owner_id=tenant_id,
                        signal_symbol=snapshot.signal_symbol,
                        execution_request_id=execution_request.id,
                    )
                    executed_quantity = float(order.get("volume", lot_volume))
                    average_price = float(order.get("price", snapshot.latest_price) or snapshot.latest_price)
                    cummulative_quote_qty = average_price * executed_quantity
                    if order.get("is_queued"):
                        status = "QUEUED"
                        exchange_order_id = str(order.get("order") or order.get("job_id"))
                        notes = (
                            f"Queued MT5 market buy on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                        )
                    else:
                        status = "FILLED"
                        exchange_order_id = str(order.get("order") or order.get("deal"))
                        notes = (
                            f"Live MT5 market buy on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                        )
                else:
                    order = await self.binance.place_market_buy(
                        snapshot.execution_symbol,
                        quote_amount,
                        client_order_id=client_order_id,
                    )
                    executed_quantity = float(order.get("executedQty", quantity))
                    cummulative_quote_qty = float(order.get("cummulativeQuoteQty", quote_amount))
                    average_price = (
                        cummulative_quote_qty / executed_quantity if executed_quantity else snapshot.latest_price
                    )
                    status = order.get("status", "FILLED")
                    exchange_order_id = str(order.get("orderId"))
                    notes = (
                        f"Live Binance market buy on {snapshot.execution_symbol} | "
                        f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                    )
                    protection_result = await self._ensure_binance_protection_orders(
                        snapshot.execution_symbol,
                        Decimal(str(executed_quantity)),
                        snapshot.stop_loss,
                    )
                    if protection_result:
                        notes = f"{notes} | protection={protection_result}"
                is_dry_run = False
            else:
                executed_quantity = float(quantity)
                average_price = snapshot.latest_price
                cummulative_quote_qty = average_price * executed_quantity
                status = "SIMULATED"
                exchange_order_id = None
                notes = (
                    f"Dry run market buy using {snapshot.market_data_provider} market data on {snapshot.execution_symbol} | "
                    f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                )
                is_dry_run = True

            trade = Trade(
                tenant_id=tenant_id,
                symbol=snapshot.signal_symbol,
                signal_symbol=snapshot.signal_symbol,
                execution_symbol=snapshot.execution_symbol,
                side="BUY",
                quantity=executed_quantity,
                price=average_price,
                quote_amount=cummulative_quote_qty,
                rsi_value=snapshot.rsi,
                signal="BUY",
                status=status,
                exchange_order_id=exchange_order_id,
                broker_position_id=exchange_order_id,
                intended_price=snapshot.latest_price,
                fill_price=average_price,
                slippage_pct=(
                    abs((average_price - snapshot.latest_price) / snapshot.latest_price) * 100.0
                    if snapshot.latest_price > 0
                    else 0.0
                ),
                fee_amount=float(cummulative_quote_qty) * float(self.settings.fee_rate),
                entry_stop_loss=snapshot.stop_loss,
                entry_take_profit=snapshot.take_profit,
                strategy_weights=self._strategy_weights_json(snapshot),
                strategy_config_id=getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None),
                confidence=snapshot.confidence,
                equity_before=equity_before,
                equity_after=await self._estimate_equity(snapshot),
                realized_pnl=None,
                realized_pnl_pct=None,
                outcome="OPEN",
                reconciliation_status=("QUEUED" if status == "QUEUED" else ("PENDING" if self.settings.can_place_live_orders else "SKIPPED")),
                is_dry_run=is_dry_run,
                notes=notes,
            )
            db.add(trade)
            db.commit()
            db.refresh(trade)
            self.strategy_attribution.record_entry(
                db,
                trade=trade,
                strategy_details=snapshot.strategy_details,
                regime=snapshot.regime,
                timeframe=self.settings.effective_strategy_candle_interval,
                probabilities={
                    name: estimate.value
                    for name, estimate in self.strategy_calibrator.cell_estimates(
                        db,
                        timeframe=self.settings.effective_strategy_candle_interval,
                        regime=snapshot.regime,
                        strategy_ids=[str(item.get("name")) for item in snapshot.strategy_details],
                    ).items()
                },
            )
            self.position_management.register_entry(db, trade)
            self._complete_execution_request(
                db,
                execution_request,
                status=status,
                broker_order_id=exchange_order_id,
            )
            await self._record_execution_cost_observation(db, snapshot, trade)
            return trade
        except Exception as exc:
            db.rollback()
            self._complete_execution_request(db, execution_request, status="FAILED", error=str(exc))
            raise

    async def _resolve_buy_quote_amount(self, snapshot: MarketSnapshot, rules: SymbolRules) -> Decimal:
        # One copy lives in TradingService. This helper calls it.
        return await self._get_trading_service()._resolve_buy_quote_amount(snapshot, rules)

    def _extract_free_balance(self, account: dict[str, Any], asset: str) -> Decimal:
        for balance in account.get("balances", []):
            if balance["asset"] == asset:
                return Decimal(str(balance.get("free", "0")))
        return Decimal("0")

    async def execute_sell(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        tenant_id: str | None = None,
    ) -> Trade:
        tenant_id = tenant_id or "local"
        rules = snapshot.rules
        target_quantity = Decimal(str(snapshot.position_quantity))
        idempotency_key = self._build_idempotency_key(snapshot, "SELL", request_id=request_id)
        client_order_id = self._build_client_order_id(idempotency_key, "SELL")
        account_scope = self._current_execution_account_scope()
        execution_request = self._register_execution_request(
            db,
            snapshot,
            action="SELL",
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
        )
        equity_before = await self._estimate_equity(snapshot)
        closed_position_ticket: int | None = None

        try:
            if self.settings.can_place_live_orders:
                if self.settings.effective_execution_provider == "mt5":
                    position = await self._resolve_mt5_long_position_to_close(snapshot.execution_symbol)
                    closed_position_ticket = int(position["ticket"])
                    lot_volume = Decimal(str(position["volume"]))
                    order = await self.mt5_execution.close_position(
                        db,
                        snapshot.execution_symbol,
                        lot_volume,
                        position_ticket=closed_position_ticket,
                        client_order_id=client_order_id,
                        owner_id=tenant_id,
                        signal_symbol=snapshot.signal_symbol,
                        execution_request_id=execution_request.id,
                    )
                    executed_quantity = float(order.get("volume", lot_volume))
                    average_price = float(order.get("price", snapshot.latest_price) or snapshot.latest_price)
                    cummulative_quote_qty = average_price * executed_quantity
                    if order.get("is_queued"):
                        status = "QUEUED"
                        exchange_order_id = str(order.get("order") or order.get("job_id"))
                        notes = (
                            f"Queued MT5 market sell on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                        )
                    else:
                        status = "FILLED"
                        exchange_order_id = str(order.get("order") or order.get("deal"))
                        notes = (
                            f"Live MT5 market sell on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                        )
                else:
                    account = await self.binance.get_account_info()
                    free_balance = self._extract_free_balance(account, rules.base_asset)
                    sell_quantity = round_step_size(min(target_quantity, free_balance), rules.step_size)
                    if sell_quantity < rules.min_qty:
                        raise ValueError(
                            f"Free balance {decimal_to_string(sell_quantity)} is below minimum sell quantity {decimal_to_string(rules.min_qty)}."
                        )
                    order = await self.binance.place_market_sell(
                        snapshot.execution_symbol,
                        sell_quantity,
                        client_order_id=client_order_id,
                    )
                    executed_quantity = float(order.get("executedQty", sell_quantity))
                    cummulative_quote_qty = float(order.get("cummulativeQuoteQty", snapshot.latest_price * executed_quantity))
                    average_price = (
                        cummulative_quote_qty / executed_quantity if executed_quantity else snapshot.latest_price
                    )
                    status = order.get("status", "FILLED")
                    exchange_order_id = str(order.get("orderId"))
                    notes = (
                        f"Live Binance market sell on {snapshot.execution_symbol} | "
                        f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                    )
                is_dry_run = False
            else:
                sell_quantity = round_step_size(target_quantity, rules.step_size)
                if sell_quantity < rules.min_qty:
                    raise ValueError(
                        f"Position {decimal_to_string(sell_quantity)} is below minimum sell quantity {decimal_to_string(rules.min_qty)}."
                    )
                executed_quantity = float(sell_quantity)
                average_price = snapshot.latest_price
                cummulative_quote_qty = average_price * executed_quantity
                status = "SIMULATED"
                exchange_order_id = None
                notes = (
                    f"Dry run market sell using {snapshot.market_data_provider} market data on {snapshot.execution_symbol} | "
                    f"signal={snapshot.signal_symbol} | strategies: {", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"}"
                )
                is_dry_run = True

            fee_amount = float(cummulative_quote_qty) * float(self.settings.fee_rate)
            realized_pnl, realized_pnl_pct = self._estimate_realized_pnl_for_sell(
                db,
                signal_symbol=snapshot.signal_symbol,
                execution_symbol=snapshot.execution_symbol,
                sell_quantity=float(executed_quantity),
                sell_quote_amount=float(cummulative_quote_qty),
                sell_fee_amount=fee_amount,
            )

            trade = Trade(
                tenant_id=tenant_id,
                symbol=snapshot.signal_symbol,
                signal_symbol=snapshot.signal_symbol,
                execution_symbol=snapshot.execution_symbol,
                side="SELL",
                quantity=executed_quantity,
                price=average_price,
                quote_amount=cummulative_quote_qty,
                rsi_value=snapshot.rsi,
                signal="SELL",
                status=status,
                exchange_order_id=exchange_order_id,
                broker_position_id=str(closed_position_ticket) if closed_position_ticket is not None else exchange_order_id,
                intended_price=snapshot.latest_price,
                fill_price=average_price,
                slippage_pct=(
                    abs((average_price - snapshot.latest_price) / snapshot.latest_price) * 100.0
                    if snapshot.latest_price > 0
                    else 0.0
                ),
                fee_amount=fee_amount,
                entry_stop_loss=snapshot.stop_loss,
                entry_take_profit=snapshot.take_profit,
                strategy_weights=self._strategy_weights_json(snapshot),
                strategy_config_id=getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None),
                confidence=snapshot.confidence,
                equity_before=equity_before,
                equity_after=await self._estimate_equity(snapshot),
                realized_pnl=realized_pnl,
                realized_pnl_pct=realized_pnl_pct,
                outcome=(
                    "OPEN"
                    if realized_pnl is None
                    else "PROFIT" if realized_pnl > 0
                    else "LOSS" if realized_pnl < 0
                    else "BREAKEVEN"
                ),
                reconciliation_status=("QUEUED" if status == "QUEUED" else ("PENDING" if self.settings.can_place_live_orders else "SKIPPED")),
                is_dry_run=is_dry_run,
                notes=notes,
            )
            db.add(trade)
            db.commit()
            db.refresh(trade)
            if status != "QUEUED":
                self.strategy_attribution.close_open(db, exit_trade=trade)
                self.position_management.close_symbol(db, snapshot.execution_symbol, tenant_id)
            self._complete_execution_request(
                db,
                execution_request,
                status=status,
                broker_order_id=exchange_order_id,
            )
            await self._record_execution_cost_observation(db, snapshot, trade)
            return trade
        except Exception as exc:
            db.rollback()
            self._complete_execution_request(db, execution_request, status="FAILED", error=str(exc))
            raise

    async def build_snapshot_for_symbol(self, db: Session, market_data_symbol: str) -> MarketSnapshot:
        return await self._get_trading_service()._build_snapshot(db, symbol_override=market_data_symbol)

    async def build_snapshot_with_runtime_settings(
        self, db: Session, runtime_settings: Settings, market_data_symbol: str | None = None
    ) -> MarketSnapshot:
        # This creates a temporary service with runtime settings
        # For now, delegate to the trading service's method
        return await self._get_trading_service().build_snapshot_with_runtime_settings(
            db, runtime_settings, market_data_symbol
        )

    async def build_snapshot(self, db: Session) -> MarketSnapshot:
        """Build a market snapshot using the current settings."""
        return await self.build_snapshot_with_runtime_settings(db, self.settings)

    async def run_auto_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self._get_trading_service().run_auto_cycle(db, request_id=request_id)

    async def run_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self._get_trading_service().run_cycle(db, request_id=request_id)
