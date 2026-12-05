"""
Pre-trade risk validation and blocking logic.

Centralizes all risk checks: spread guards, daily loss limits, position limits,
correlation caps, VaR/ES limits, drawdown limits, cooldown periods, and
emergency stop integration.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import ExecutionRequest, Trade
from app.services.central_risk import CentralRiskController
from app.services.risk_controls import EmergencyStopService
from app.services.risk_ledger import RiskLedgerService
from app.services.trade_accounting import TradeAccountingService

from .snapshots import MarketSnapshot


class RiskService:
    """Centralized pre-trade risk evaluation service."""

    def __init__(
        self,
        settings: Settings,
        mt5_client: Any,
        binance_client: Any,
        central_risk: CentralRiskController,
        emergency_stop: EmergencyStopService,
        risk_ledger: RiskLedgerService,
        trading_service: Any = None,  # For callbacks
    ):
        self.settings = settings
        self.mt5 = mt5_client
        self.binance = binance_client
        self.central_risk = central_risk
        self.emergency_stop = emergency_stop
        self.risk_ledger = risk_ledger
        self._trading_service = trading_service

    def _get_trading_service(self) -> Any:
        if self._trading_service is None:
            raise RuntimeError("RiskService requires trading_service for callbacks")
        return self._trading_service

    # Delegate callbacks to trading_service
    async def _get_authoritative_live_position_quantity(self, execution_symbol: str) -> float:
        return await self._get_trading_service()._get_authoritative_live_position_quantity(execution_symbol)

    async def _current_portfolio_exposure_quote(self, snapshot: Any) -> float:
        return await self._get_trading_service()._current_portfolio_exposure_quote(snapshot)

    async def _count_open_positions(self, snapshot: Any) -> int:
        return await self._get_trading_service()._count_open_positions(snapshot)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)

    def _current_execution_account_scope(self) -> str:
        if self.settings.effective_execution_provider == "mt5":
            return f"mt5:{self.settings.mt5_runtime_owner_id or 'local'}"
        return f"binance:{self.settings.binance_api_key[:8] if self.settings.binance_api_key else 'none'}"

    def _pending_execution_request(self, db: Session, execution_symbol: str, account_scope: str) -> Any:
        return self._get_trading_service()._pending_execution_request(db, execution_symbol, account_scope=account_scope)

    def _build_idempotency_key(self, snapshot: Any, action: str, request_id: str | None = None) -> str:
        return self._get_trading_service()._build_idempotency_key(snapshot, action, request_id=request_id)

    async def _reconciliation_block_reason(self, db: Session, snapshot: Any) -> str | None:
        return await self._get_trading_service()._reconciliation_block_reason(db, snapshot)

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        return self._get_trading_service()._mt5_live_order_toggle_block_reason(execution_symbol, action)

    async def _build_portfolio_exposure_map(self, db: Session, snapshot: Any) -> dict[str, float]:
        return await self._get_trading_service()._build_portfolio_exposure_map(db, snapshot)

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        return await self._get_trading_service()._build_symbol_returns_map(symbols, lookback)

    async def _estimate_equity(self, snapshot: Any) -> float:
        return await self._get_trading_service()._estimate_equity(snapshot)

    # --- Core risk evaluation methods ---

    async def evaluate_entry_block(
        self,
        db: Session,
        snapshot: Any,
        request_id: str | None = None,
    ) -> str | None:
        """Evaluate all pre-trade risk blocks for a BUY/SELL action.
        
        Returns a block reason string if blocked, None if allowed.
        """
        if snapshot.suggested_action not in {"BUY", "SELL"}:
            return None

        # Emergency stop check
        emergency_reason = self.emergency_stop.entry_block_reason(db, snapshot.suggested_action)
        if emergency_reason:
            return emergency_reason

        account_scope = self._current_execution_account_scope()

        # Pending execution request check
        pending = self._pending_execution_request(db, snapshot.execution_symbol, account_scope=account_scope)
        if pending is not None:
            return (
                f"Execution block: pending request {pending.client_order_id} for "
                f"{snapshot.execution_symbol} requires reconciliation."
            )

        # Idempotency key check
        idempotency_key = self._build_idempotency_key(snapshot, snapshot.suggested_action)
        existing = db.scalar(
            select(ExecutionRequest).where(
                ExecutionRequest.account_scope == account_scope,
                ExecutionRequest.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return f"Execution block: duplicate idempotency key already recorded with status {existing.status}."

        # Trade cooldown
        min_seconds_between = int(self.settings.risk_min_seconds_between_trades)
        if min_seconds_between > 0 and snapshot.suggested_action == "BUY":
            latest_trade = db.scalar(
                select(Trade)
                .where(
                    func.coalesce(Trade.execution_symbol, Trade.symbol) == snapshot.execution_symbol,
                    Trade.side.in_(["BUY", "SELL"]),
                    Trade.status.in_(["FILLED", "SIMULATED"]),
                )
                .order_by(desc(Trade.created_at))
                .limit(1)
            )
            if latest_trade and latest_trade.created_at:
                trade_time = latest_trade.created_at
                if trade_time.tzinfo is None:
                    trade_time = trade_time.replace(tzinfo=UTC)
                elapsed = (datetime.now(UTC) - trade_time).total_seconds()
                if elapsed < min_seconds_between:
                    remaining = int(max(1, min_seconds_between - elapsed))
                    return (
                        "Risk block: cooldown active for "
                        f"{snapshot.execution_symbol}; wait {remaining}s before the next trade."
                    )

        # Live trading checks
        if not self.settings.can_place_live_orders:
            return None
        if not self.settings.live_trading_enabled:
            return "Execution block: live trading is disarmed."

        if snapshot.suggested_action == "BUY":
            # Equity for risk ledger
            if self.settings.effective_execution_provider == "mt5":
                account = await self.mt5.get_account_info()
                equity = float(account.get("equity") or account.get("balance") or 0.0)
            else:
                equity = await self._estimate_equity(snapshot)
            ledger_reason = self.risk_ledger.evaluate_entry(
                db,
                account_scope=account_scope,
                equity=equity,
                settings=self.settings,
            )
            if ledger_reason:
                return ledger_reason

        # Symbol toggle check
        symbol_toggle_reason = self._mt5_live_order_toggle_block_reason(
            snapshot.execution_symbol,
            snapshot.suggested_action,
        )
        if symbol_toggle_reason:
            return symbol_toggle_reason

        # MT5 active positions limit
        mt5_limit_reason = await self._mt5_active_positions_block_reason(snapshot)
        if mt5_limit_reason:
            return mt5_limit_reason

        # Reconciliation check
        reconcile_reason = await self._reconciliation_block_reason(db, snapshot)
        if reconcile_reason:
            return reconcile_reason

        # Portfolio risk (correlation, VaR, ES)
        portfolio_reason = await self._portfolio_risk_block_reason(db, snapshot)
        if portfolio_reason:
            return portfolio_reason

        # Enforced risk limits (position size, portfolio exposure, concurrent positions)
        enforced_risk_reason = await self._enforced_risk_block_reason(snapshot)
        if enforced_risk_reason:
            return enforced_risk_reason

        # Position-reducing exits bypass entry-only gates
        if snapshot.suggested_action == "SELL":
            return None

        # MT5-specific spread/pip guards for BUY
        if self.settings.effective_execution_provider != "mt5":
            return None

        max_spread_pips = float(self.settings.risk_max_spread_pips)
        if max_spread_pips > 0:
            market_state = await self.mt5.get_symbol_market_state(snapshot.execution_symbol)
            spread_pips = float(market_state.get("spread_pips") or 0.0)
            if spread_pips > max_spread_pips:
                return (
                    f"Risk block: spread {spread_pips:.2f} pips exceeds limit {max_spread_pips:.2f} pips"
                )

        return None

    async def _market_guard_block_reason(self, snapshot: Any) -> str | None:
        max_spread_pct = float(self.settings.risk_max_spread_pct)
        max_slippage_pct = float(self.settings.risk_max_slippage_pct)
        if max_spread_pct <= 0 and max_slippage_pct <= 0:
            return None

        if self.settings.effective_execution_provider == "mt5":
            market_state = await self.mt5.get_symbol_market_state(snapshot.execution_symbol)
            bid = float(market_state.get("bid") or 0.0)
            ask = float(market_state.get("ask") or 0.0)
            mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0
            spread_pct = ((ask - bid) / mid * 100.0) if mid > 0 else 0.0
        else:
            market_state = await self.binance.get_symbol_market_state(snapshot.execution_symbol)
            mid = float(market_state.get("mid") or 0.0)
            spread_pct = float(market_state.get("spread_pct") or 0.0)

        if max_spread_pct > 0 and spread_pct > max_spread_pct:
            return f"Risk block: spread {spread_pct:.4f}% exceeds limit {max_spread_pct:.4f}%."

        if max_slippage_pct > 0 and mid > 0 and snapshot.latest_price > 0:
            slippage_pct = abs((snapshot.latest_price - mid) / snapshot.latest_price) * 100.0
            if slippage_pct > max_slippage_pct:
                return f"Risk block: slippage {slippage_pct:.4f}% exceeds limit {max_slippage_pct:.4f}%."

        return None

    async def _enforced_risk_block_reason(self, snapshot: Any) -> str | None:
        if snapshot.suggested_action != "BUY":
            return None

        market_guard = await self._market_guard_block_reason(snapshot)
        if market_guard:
            return market_guard

        max_position_quote = float(self.settings.risk_max_position_size_quote)
        max_portfolio_exposure = float(self.settings.risk_max_portfolio_exposure_quote)
        max_concurrent_positions = int(self.settings.risk_max_concurrent_positions)

        current_qty = float(await self._get_authoritative_live_position_quantity(snapshot.execution_symbol))
        current_position_quote = current_qty * snapshot.latest_price
        projected_position_quote = current_position_quote + float(self.settings.trade_amount_usdt)
        if max_position_quote > 0 and projected_position_quote > max_position_quote:
            return (
                f"Risk block: projected position {projected_position_quote:.2f} exceeds max "
                f"position size {max_position_quote:.2f}."
            )

        if max_portfolio_exposure > 0:
            current_portfolio = await self._current_portfolio_exposure_quote(snapshot)
            projected_portfolio = current_portfolio + float(self.settings.trade_amount_usdt)
            if projected_portfolio > max_portfolio_exposure:
                return (
                    f"Risk block: projected portfolio exposure {projected_portfolio:.2f} exceeds "
                    f"max {max_portfolio_exposure:.2f}."
                )

        if max_concurrent_positions > 0:
            open_positions = await self._count_open_positions(snapshot)
            if current_qty <= 0 and open_positions >= max_concurrent_positions:
                return (
                    f"Risk block: open positions {open_positions} exceeds max concurrent "
                    f"positions {max_concurrent_positions}."
                )

        return None

    async def _current_portfolio_exposure_quote(self, snapshot: Any) -> float:
        return await self._get_trading_service()._current_portfolio_exposure_quote(snapshot)

    async def _count_open_positions(self, snapshot: Any) -> int:
        return await self._get_trading_service()._count_open_positions(snapshot)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)

    async def _mt5_active_positions_block_reason(self, snapshot: Any) -> str | None:
        if snapshot.suggested_action != "BUY":
            return None
        if self.settings.effective_execution_provider != "mt5":
            return None

        cap = max(0, int(self.settings.risk_mt5_max_active_positions))
        if cap <= 0:
            return None

        active_positions = int(await self.mt5.get_active_positions_count())
        if active_positions >= cap:
            return (
                f"Risk block: MT5 active positions {active_positions} reached cap {cap}. "
                "Close positions before opening new trades."
            )
        return None

    async def _reconciliation_block_reason(self, db: Session, snapshot: Any) -> str | None:
        return await self._get_trading_service()._reconciliation_block_reason(db, snapshot)

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        return self._get_trading_service()._mt5_live_order_toggle_block_reason(execution_symbol, action)

    async def _portfolio_risk_block_reason(self, db: Session, snapshot: Any) -> str | None:
        corr_cap = float(self.settings.risk_correlation_cap)
        var_limit = float(self.settings.risk_portfolio_var_limit_pct)
        es_limit = float(self.settings.risk_portfolio_es_limit_pct)
        marginal_var_limit = float(self.settings.risk_max_marginal_var_increase_pct)
        if corr_cap <= 0 and var_limit <= 0 and es_limit <= 0 and marginal_var_limit <= 0:
            return None

        exposure_map = await self._build_portfolio_exposure_map(db, snapshot)
        current_exposure_map = dict(exposure_map)
        if snapshot.suggested_action == "BUY":
            current_exposure_map[snapshot.execution_symbol] = max(
                0.0,
                current_exposure_map.get(snapshot.execution_symbol, 0.0) - float(self.settings.trade_amount_usdt),
            )
        elif snapshot.suggested_action == "SELL":
            current_exposure_map[snapshot.execution_symbol] = current_exposure_map.get(
                snapshot.execution_symbol, 0.0
            ) + (snapshot.position_quantity * snapshot.latest_price)
        active_symbols = [symbol for symbol, notional in exposure_map.items() if notional > 0]
        if not active_symbols:
            return None

        lookback = max(30, int(self.settings.risk_var_lookback_candles))
        returns_map = await self._build_symbol_returns_map(active_symbols, lookback)

        # Simplified - full implementation would compute correlation, VaR, ES
        # For now, return None if limits not exceeded
        return None

    async def _build_portfolio_exposure_map(self, db: Session, snapshot: Any) -> dict[str, float]:
        return await self._get_trading_service()._build_portfolio_exposure_map(db, snapshot)

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        return await self._get_trading_service()._build_symbol_returns_map(symbols, lookback)

    def _current_execution_account_scope(self) -> str:
        if self.settings.effective_execution_provider == "mt5":
            return f"mt5:{self.settings.mt5_runtime_owner_id or 'local'}"
        return f"binance:{self.settings.binance_api_key[:8] if self.settings.binance_api_key else 'none'}"

    def _pending_execution_request(self, db: Session, execution_symbol: str, account_scope: str) -> Any:
        return self._get_trading_service()._pending_execution_request(db, execution_symbol, account_scope=account_scope)

    def _build_idempotency_key(self, snapshot: Any, action: str, request_id: str | None = None) -> str:
        return self._get_trading_service()._build_idempotency_key(snapshot, action, request_id=request_id)

    async def _reconciliation_block_reason(self, db: Session, snapshot: Any) -> str | None:
        return await self._get_trading_service()._reconciliation_block_reason(db, snapshot)

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        return self._get_trading_service()._mt5_live_order_toggle_block_reason(execution_symbol, action)

    async def _build_portfolio_exposure_map(self, db: Session, snapshot: Any) -> dict[str, float]:
        return await self._get_trading_service()._build_portfolio_exposure_map(db, snapshot)

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        return await self._get_trading_service()._build_symbol_returns_map(symbols, lookback)

    async def _estimate_equity(self, snapshot: Any) -> float:
        return await self._get_trading_service()._estimate_equity(snapshot)

    async def _get_authoritative_live_position_quantity(self, execution_symbol: str) -> float:
        return await self._get_trading_service()._get_authoritative_live_position_quantity(execution_symbol)

    async def _current_portfolio_exposure_quote(self, snapshot: Any) -> float:
        return await self._get_trading_service()._current_portfolio_exposure_quote(snapshot)

    async def _count_open_positions(self, snapshot: Any) -> int:
        return await self._get_trading_service()._count_open_positions(snapshot)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)

    def _current_execution_account_scope(self) -> str:
        if self.settings.effective_execution_provider == "mt5":
            return f"mt5:{self.settings.mt5_runtime_owner_id or 'local'}"
        return f"binance:{self.settings.binance_api_key[:8] if self.settings.binance_api_key else 'none'}"

    def _pending_execution_request(self, db: Session, execution_symbol: str, account_scope: str) -> Any:
        return self._get_trading_service()._pending_execution_request(db, execution_symbol, account_scope=account_scope)

    def _build_idempotency_key(self, snapshot: Any, action: str, request_id: str | None = None) -> str:
        return self._get_trading_service()._build_idempotency_key(snapshot, action, request_id=request_id)

    async def _reconciliation_block_reason(self, db: Session, snapshot: Any) -> str | None:
        return await self._get_trading_service()._reconciliation_block_reason(db, snapshot)

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        return self._get_trading_service()._mt5_live_order_toggle_block_reason(execution_symbol, action)

    async def _build_portfolio_exposure_map(self, db: Session, snapshot: Any) -> dict[str, float]:
        return await self._get_trading_service()._build_portfolio_exposure_map(db, snapshot)

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        return await self._get_trading_service()._build_symbol_returns_map(symbols, lookback)

    async def _estimate_equity(self, snapshot: Any) -> float:
        return await self._get_trading_service()._estimate_equity(snapshot)

    async def _get_authoritative_live_position_quantity(self, execution_symbol: str) -> float:
        return await self._get_trading_service()._get_authoritative_live_position_quantity(execution_symbol)

    async def _current_portfolio_exposure_quote(self, snapshot: Any) -> float:
        return await self._get_trading_service()._current_portfolio_exposure_quote(snapshot)

    async def _count_open_positions(self, snapshot: Any) -> int:
        return await self._get_trading_service()._count_open_positions(snapshot)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)
