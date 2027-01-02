from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import random
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from statistics import mean, pstdev
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import PUBLIC_FALLBACK_SYMBOL, Settings
from app.config import _to_coinbase_product_id, _to_dash_symbol, _to_kraken_symbol
from app.services.exness import ExnessMarketDataClient
from app.models import (
    BrokerFillJournal,
    BrokerPositionJournal,
    ExecutionRequest,
    PositionManagementState,
    TenantRuntimeState,
    Trade,
    SignalJournal,
)
from app.services.binance import BinanceClient, SymbolRules, decimal_to_string, round_step_size
from app.services.coinbase import CoinbaseMarketDataClient
from app.services.central_risk import CentralRiskController
from app.services.credits import bucket_row, balance, consume_credits, cost_for
from app.services.decision_policy import DecisionPolicy, DecisionPolicyInput
from app.services.execution_costs import ExecutionCostService
from app.services.indicators import calculate_rsi
from app.services.kraken import KrakenMarketDataClient
from app.services.ml import MLSignalService
from app.domain.strategy.feature_engineering import infer_asset_class
from app.domain.strategy.signal_engine import SignalEngine, signal_candles_from_series
from app.services.macro_data import MacroDataService
from app.services.mt5_execution import Mt5ExecutionService
from app.services.mt5 import Mt5TradingClient
from app.services.okx import OkxMarketDataClient
from app.services.performance import calculate_performance
from app.services.tenancy import CurrentPrincipal, PlatformScope, TenantScope, set_database_tenant
from app.services.position_sizing import Mt5PositionSizer
from app.services.position_management import PositionManagementService
from app.domain.strategy.modules.mean_reversion import MAX_HOLD_BARS as MEAN_REVERSION_MAX_HOLD_BARS
from app.domain.analysis import ProfessionalAnalysisService
from app.domain.analysis.session_analyzer import SessionAnalyzer
from app.services.news_calendar import NewsCalendarService
from app.services.paper_ledger import PAPER_DISCLAIMER, PaperLedgerError, PaperLedgerService
from app.services.paper_fills import (
    check_protective_exit,
    interval_seconds,
    paper_fill_price,
    paper_swap,
)
from app.services.risk_controls import EmergencyStopService
from app.services.risk_ledger import RiskLedgerService
from app.services.strategy_attribution import StrategyAttributionService, StrategyProbabilityCalibrator
from app.services.strategy_runtime import paper_runtime_update, strategy_parameters_from_settings
from app.services.trade_accounting import TradeAccountingService
from app.domain.trading import MarketSnapshot, ExecutionBlockedError
from app.domain.trading.snapshots import trade_to_dict
from app.domain.trading.execution import ExecutionService
from app.domain.trading.risk import RiskService
from app.domain.trading.reconciliation import ReconciliationService
from app.domain.trading.symbols import SymbolService
from app.domain.trading.backtesting import BacktestingService

from app.domain.strategy.engine import PaperStrategyEngine, SingleStrategyEngine, StrategyEngine
from app.domain.strategy.modules.utils import _atr_pct, _ema
from app.domain.strategy.types import StrategyDecision


_TIMEFRAME_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def _setup_time_stop_policy(strategy_names: list[str], timeframe: str) -> dict[str, Any]:
    """Return the exit-policy fields for a setup's own time stop.

    Mean-reversion states a 20-bar time stop in its exit rule. Position
    management enforces it from entry when the setup is one of the selected
    strategies. Other setups keep only the global maximum holding time.
    """
    names = {str(name).strip().lower() for name in (strategy_names or [])}
    if "mean-reversion" not in names:
        return {}
    minutes_per_bar = _TIMEFRAME_MINUTES.get(str(timeframe or "").strip().lower(), 60)
    return {
        "time_stop_minutes": float(MEAN_REVERSION_MAX_HOLD_BARS * minutes_per_bar),
        "time_stop_bars": int(MEAN_REVERSION_MAX_HOLD_BARS),
        "time_stop_label": "Mean-reversion",
    }


def _closed_closes_from_klines(klines: list[list[Any]]) -> list[float]:
    """Closes from closed bars only. The last provider row is still forming."""
    closes = [float(item[4]) for item in klines if len(item) > 4]
    return closes[:-1] if len(closes) > 1 else closes


def _ema_stack_trend_from_closes(closes: list[float]) -> str:
    """Higher-timeframe trend from a 20/50 EMA stack."""
    if len(closes) < 50:
        return "none"
    fast = _ema(closes, 20)
    slow = _ema(closes, 50)
    if fast > slow:
        return "up"
    if fast < slow:
        return "down"
    return "none"


class TradingService:
    def __init__(
        self,
        settings: Settings,
        binance_client: BinanceClient | None = None,
        market_data_client: Any | None = None,
        mt5_client: Any | None = None,
        mt5_execution_service: Mt5ExecutionService | None = None,
    ):
        self.settings = settings
        self.binance = binance_client or BinanceClient(settings)
        self.mt5 = mt5_client or Mt5TradingClient(settings)
        self.mt5_execution = mt5_execution_service or Mt5ExecutionService(settings, mt5_client=self.mt5)
        _mode = str(getattr(settings, "strategy_execution_mode", "all")).lower()
        _strategy_parameters = strategy_parameters_from_settings(settings)
        if _mode == "single":
            self.strategy_engine = SingleStrategyEngine(settings, strategy_parameters=_strategy_parameters)
        else:
            self.strategy_engine = StrategyEngine(settings, strategy_parameters=_strategy_parameters)
        if _mode == "single":
            chosen = str(getattr(settings, "single_strategy_name", "") or "").strip()
            names = list(getattr(self.strategy_engine, "active_strategy_names", []) or [])
            if not chosen and names:
                chosen = names[0]
            if chosen:
                self.strategy_engine.apply_governance([chosen])
        self.emergency_stop = EmergencyStopService()
        self.risk_ledger = RiskLedgerService()
        self.mt5_position_sizer = Mt5PositionSizer()
        self.position_management = PositionManagementService(settings)
        self.strategy_attribution = StrategyAttributionService()
        self.strategy_calibrator = StrategyProbabilityCalibrator()
        self.central_risk = CentralRiskController()
        self._market_data_client = market_data_client
        self._market_data_clients: dict[str, Any] = {}
        self._symbol_locks: dict[str, asyncio.Lock] = {}
        self._broker_positions: dict[str, float] = {}
        self._broker_open_orders: dict[str, list[dict[str, Any]]] = {}
        self.ml_service = MLSignalService(settings.ml_model_path)
        _engine_key = str(getattr(settings, "signal_engine_key", "v2") or "v2").strip().lower()
        _min_conf = 0.45
        if _engine_key == "rsi":
            _min_conf = float(getattr(settings, "signal_min_confidence_rsi", 0.45) or 0.45)
        elif _engine_key == "ema":
            _min_conf = float(getattr(settings, "signal_min_confidence_ema", 0.45) or 0.45)
        elif _engine_key == "beacon_v3":
            _min_conf = float(getattr(settings, "signal_min_confidence_rsi", 0.45) or 0.45)
        else:
            _min_conf = float(getattr(settings, "signal_min_confidence_v2", 0.45) or 0.45)
        self.signal_engine = SignalEngine(model_path=settings.signal_model_path, engine_key=_engine_key, min_confidence=_min_conf)
        self._ml_last_retrain_ts: float | None = None
        self._last_signal_by_symbol: dict[str, str] = {}
        self._last_signal_confidence: dict[str, float] = {}
        self._auto_trade_disabled_symbols: set[str] = set()
        self._auto_trade_state_path = Path(settings.auto_trade_state_path)
        self._load_auto_trade_disabled()
        # Domain services (lazy initialization to avoid circular deps)
        self._execution: ExecutionService | None = None
        self._risk: RiskService | None = None
        self._reconciliation: ReconciliationService | None = None
        self._symbols: SymbolService | None = None
        self._backtesting: BacktestingService | None = None
        self._strategy_governance: Any = None

    @property
    def execution(self) -> ExecutionService:
        if self._execution is None:
            self._execution = ExecutionService(
                self.settings,
                self,  # trading_service holds the real buy/sell logic
            )
        return self._execution

    @property
    def risk(self) -> RiskService:
        if self._risk is None:
            self._risk = RiskService(
                self.settings,
                self.mt5,
                self.binance,
                self.central_risk,
                self.emergency_stop,
                self.risk_ledger,
                self,  # trading_service for callbacks
            )
        return self._risk

    @property
    def reconciliation(self) -> ReconciliationService:
        if self._reconciliation is None:
            self._reconciliation = ReconciliationService(
                self.settings,
                self.mt5,
                self.binance,
                self,  # trading_service for callbacks
            )
        return self._reconciliation

    @property
    def symbols(self) -> SymbolService:
        if self._symbols is None:
            self._symbols = SymbolService(self.settings)
        return self._symbols

    @property
    def backtesting(self) -> BacktestingService:
        if self._backtesting is None:
            self._backtesting = BacktestingService(self.settings, self.strategy_engine, self._market_data_clients, self)
        return self._backtesting

    # --- Delegation methods for public API ---

    async def build_snapshot(self, db: Session) -> MarketSnapshot:
        return await self.execution.build_snapshot(db)

    async def build_snapshot_for_symbol(self, db: Session, market_data_symbol: str) -> MarketSnapshot:
        return await self.execution.build_snapshot_for_symbol(db, market_data_symbol)

    async def build_snapshot_with_runtime_settings(
        self, db: Session, runtime_settings: Settings, market_data_symbol: str | None = None
    ) -> MarketSnapshot:
        return await self.execution.build_snapshot_with_runtime_settings(db, runtime_settings, market_data_symbol)

    async def run_auto_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self.execution.run_auto_cycle(db, request_id=request_id)

    async def run_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        return await self.execution.run_cycle(db, request_id=request_id)

    async def run_backtest(
        self,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        market_data_symbol: str | None = None,
    ) -> dict[str, Any]:
        return await self.backtesting.run_backtest(
            history_limit=history_limit,
            initial_balance=initial_balance,
            trade_amount=trade_amount,
            fee_rate=fee_rate,
            market_data_symbol=market_data_symbol,
        )

    async def run_portfolio_backtest(
        self,
        symbols: list[str],
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
    ) -> dict[str, Any]:
        return await self.backtesting.run_portfolio_backtest(
            symbols=symbols,
            history_limit=history_limit,
            initial_balance=initial_balance,
        )

    async def reconcile_broker_state(self, db: Session) -> dict[str, Any]:
        return await self.reconciliation.reconcile_broker_state(db)

    async def hydrate_authoritative_state(self, db: Session) -> dict[str, Any]:
        return await self.reconciliation.hydrate_authoritative_state(db)

    # Symbol management delegation
    def get_available_execution_symbols(self) -> list[str]:
        return self.symbols.get_available_execution_symbols()

    async def run_backtest_comparison(self, **kwargs: Any) -> dict[str, Any]:
        base = await self.run_backtest(use_signal_engine=False, **kwargs)
        sig = await self.run_backtest(use_signal_engine=True, **kwargs)
        return {
            "baseline": base,
            "signal_engine": sig,
            "delta_roi_pct": round(sig.get("roi_pct", 0.0) - base.get("roi_pct", 0.0), 4),
            "delta_net_pnl": round(sig.get("net_pnl", 0.0) - base.get("net_pnl", 0.0), 2),
            "delta_trades": sig.get("completed_trades", 0) - base.get("completed_trades", 0),
        }

    def get_selected_execution_symbols(self) -> list[str]:
        return self.symbols.get_selected_execution_symbols()

    def set_selected_execution_symbols(self, symbols: list[str]) -> list[str]:
        return self.symbols.set_selected_execution_symbols(symbols)

    def get_symbol_execution_volumes(self) -> dict[str, float]:
        return self.symbols.get_symbol_execution_volumes()

    def set_symbol_execution_volume(self, symbol: str, volume_lots: float) -> dict[str, float]:
        return self.symbols.set_symbol_execution_volume(symbol, volume_lots)

    def get_mt5_live_order_toggle_states(self) -> list[dict[str, Any]]:
        return self.symbols.get_mt5_live_order_toggle_states()

    def set_mt5_live_order_symbol_enabled(self, symbol: str, enabled: bool) -> dict[str, Any]:
        return self.symbols.set_mt5_live_order_symbol_enabled(symbol, enabled)

    def _should_apply_pro_analysis_execution_plan(self, execution_symbol: str, selected_provider: str) -> bool:
        if not self.settings.pro_analysis_execution_enabled:
            return False
        if execution_symbol not in set(self.settings.effective_mt5_symbols):
            return False
        if self.settings.effective_execution_provider == "mt5":
            return True
        if self.settings.effective_market_data_provider == "mt5":
            return True
        return selected_provider == "mt5"

    async def _generate_pro_analysis_execution_plan(self, execution_symbol: str) -> dict[str, Any] | None:
        if execution_symbol not in set(self.settings.effective_mt5_symbols):
            return None
        service = ProfessionalAnalysisService(
            self.settings,
            self.mt5,
            self.strategy_engine,
            macro_snapshot=getattr(self, "_macro_snapshot_for_analysis", None),
        )
        return await service.generate_execution_plan(symbol=execution_symbol)

    def register_market_data_client(self, provider: str, client: Any) -> None:
        self._market_data_clients[provider] = client

    def get_strategy_catalog(self) -> list[dict[str, Any]]:
        return self.strategy_engine.strategy_catalog()

    def apply_strategy_governance(self, active_strategy_names: list[str]) -> None:
        self.strategy_engine.apply_governance(active_strategy_names)

    async def _resolve_mt5_lot_volume(self, snapshot: MarketSnapshot) -> Decimal:
        volumes = self.get_symbol_execution_volumes()
        configured_maximum = float(volumes.get(snapshot.execution_symbol, self.settings.mt5_volume_lots))
        account = await self.mt5.get_account_info()
        specifications = await self.mt5.get_symbol_specifications(snapshot.execution_symbol)
        equity = float(account.get("equity") or account.get("balance") or 0.0)
        decision = self.mt5_position_sizer.calculate(
            equity=equity,
            entry_price=snapshot.latest_price,
            stop_loss=snapshot.stop_loss,
            risk_pct=float(self.settings.risk_mt5_per_trade_pct),
            configured_max_lots=configured_maximum,
            specifications=specifications,
            max_risk_pct=float(self.settings.risk_max_per_trade_pct),
        )
        return decision.volume_lots

    def _strategy_note(self, snapshot: MarketSnapshot) -> str:
        return ", ".join(snapshot.strategy_names) if snapshot.strategy_names else "none"

    def _strategy_weights_json(self, snapshot: MarketSnapshot) -> str:
        return json.dumps(snapshot.strategy_weights or {}, default=str)

    def _candle_snapshot_json(self, snapshot: MarketSnapshot) -> str:
        payload = {
            "latest_price": snapshot.latest_price,
            "rsi": snapshot.rsi,
            "last_candle_open_time": snapshot.last_candle_open_time,
            "regime": snapshot.regime,
            "confidence": snapshot.confidence,
            "signal_engine_direction": snapshot.signal_engine_direction,
            "signal_engine_confidence": snapshot.signal_engine_confidence,
            "strategy_session_allowed": snapshot.strategy_session_allowed,
                        "macro_bias": snapshot.macro_bias,
            "macro_bias_available": snapshot.macro_bias_available,
            "intelligence_mode": getattr(snapshot, "intelligence_mode", None),
            "intelligence_context": getattr(snapshot, "intelligence_context", None),
        }
        return json.dumps(payload, default=str)

    def _news_context_json(self, snapshot: MarketSnapshot) -> str:
        payload = {
            "news_stand_aside": snapshot.news_stand_aside,
            "news_stand_aside_reason": snapshot.news_stand_aside_reason,
        }
        return json.dumps(payload, default=str)

    def _strategy_config_version(self, db: Session, config_id: int | None) -> int | None:
        if not config_id:
            return None
        try:
            from app.models import StrategyConfig

            config = db.get(StrategyConfig, int(config_id))
            return int(config.version) if config is not None else None
        except Exception:
            return None

    def _is_mt5_readiness_na(self, payload: dict[str, Any]) -> bool:
        values = [payload.get("comment"), payload.get("reason"), payload.get("retcode")]
        text = " ".join(str(item) for item in values if item is not None).strip().lower()
        return "n/a" in text

    def _mt5_live_order_toggle_block_reason(self, execution_symbol: str, action: str) -> str | None:
        return self.symbols._mt5_live_order_toggle_block_reason(execution_symbol, action)

    async def _estimate_equity(self, snapshot: MarketSnapshot) -> float | None:
        try:
            if self.settings.can_place_live_orders:
                if self.settings.effective_execution_provider == "mt5":
                    account = await self.mt5.get_account_info()
                    return float(account.get("equity") or account.get("balance") or 0.0)
                account = await self.binance.get_account_info()
                rules = await self.binance.get_exchange_info(snapshot.execution_symbol)
                base_free = float(self._extract_free_balance(account, rules.base_asset))
                quote_free = float(self._extract_free_balance(account, rules.quote_asset))
                return quote_free + (base_free * snapshot.latest_price)
            return None
        except Exception:
            return None

    def _slippage_pct(self, intended_price: float, fill_price: float) -> float:
        if intended_price <= 0:
            return 0.0
        return abs((fill_price - intended_price) / intended_price) * 100.0

    def _interval_seconds(self) -> int:
        interval = self.settings.effective_strategy_candle_interval
        seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
        return seconds.get(interval, 3600)

    def _to_epoch_seconds(self, timestamp: int | None) -> int | None:
        if timestamp is None:
            return None
        value = int(timestamp)
        # Some feeds return milliseconds while others return seconds.
        if value > 10_000_000_000:
            return int(value / 1000)
        return value

    def _seconds_until_candle_close(self, last_candle_open_time: int | None) -> int | None:
        open_ts = self._to_epoch_seconds(last_candle_open_time)
        if open_ts is None:
            return None
        close_ts = open_ts + self._interval_seconds()
        remaining = close_ts - int(datetime.now(UTC).timestamp())
        return max(0, remaining)

    def _confidence_threshold_for_action(self, action: str) -> float:
        if not self.settings.strategy_side_confidence_thresholds_enabled:
            return self.settings.effective_strategy_min_confidence_threshold
        if action == "BUY":
            return self.settings.effective_strategy_min_confidence_threshold_buy
        if action == "SELL":
            return self.settings.effective_strategy_min_confidence_threshold_sell
        return self.settings.effective_strategy_min_confidence_threshold

    def _get_symbol_lock(self, symbol: str) -> asyncio.Lock:
        lock = self._symbol_locks.get(symbol)
        if lock is None:
            lock = asyncio.Lock()
            self._symbol_locks[symbol] = lock
        return lock

    def _get_execution_symbol(self, symbol_override: str | None = None) -> str:
        if self.settings.can_place_live_orders and self.settings.effective_execution_provider == "mt5":
            return symbol_override or self.settings.mt5_symbol
        return self.settings.trading_symbol

    def _get_signal_symbol(self, symbol_override: str | None = None) -> str:
        if self.settings.effective_market_data_provider == "mt5":
            return symbol_override or self.settings.mt5_symbol
        if self.settings.can_place_live_orders and self.settings.effective_execution_provider == "mt5":
            return symbol_override or self.settings.mt5_symbol
        return self.settings.trading_symbol

    def _current_execution_account_scope(self) -> str:
        provider = self.settings.effective_execution_provider
        if provider == "mt5":
            login = int(self.settings.mt5_login or 0)
            server = self.settings.mt5_server.strip().lower() or "unknown"
            return f"mt5:{login}:{server}"
        if provider == "binance":
            api_key = (self.settings.binance_api_key or "").strip()
            key_fingerprint = api_key[-8:] if api_key else "default"
            return f"binance:{key_fingerprint}"
        return provider or "default"

    def _pending_execution_request(
        self,
        db: Session,
        execution_symbol: str,
        account_scope: str,
        tenant_id: str = "local",
    ) -> ExecutionRequest | None:
        statement = (
            select(ExecutionRequest)
            .where(
                ExecutionRequest.tenant_id == tenant_id,
                ExecutionRequest.account_scope == account_scope,
                ExecutionRequest.execution_symbol == execution_symbol,
                ExecutionRequest.status.in_(["PENDING", "QUEUED"]),
            )
            .order_by(desc(ExecutionRequest.created_at))
            .limit(1)
        )
        return db.scalar(statement)

    def _build_idempotency_key(
        self,
        snapshot: MarketSnapshot,
        action: str,
        request_id: str | None = None,
        tenant_id: str = "local",
    ) -> str:
        account_scope = self._current_execution_account_scope()
        scope_prefix = account_scope if tenant_id == "local" else f"{tenant_id}:{account_scope}"
        if request_id and request_id.strip():
            return f"{scope_prefix}:{request_id.strip()}"
        decision_nonce = f"{time.time_ns()}:{random.getrandbits(32)}"
        raw = (
            f"{scope_prefix}:{action}:{snapshot.execution_symbol}:{snapshot.market_data_provider}:"
            f"{snapshot.market_data_symbol}:{snapshot.last_candle_open_time or 'na'}:{decision_nonce}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _build_client_order_id(self, idempotency_key: str, action: str) -> str:
        digest = hashlib.sha1(idempotency_key.encode("utf-8")).hexdigest()[:22]
        return f"v2-{action.lower()}-{digest}"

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
        existing = db.scalar(
            select(ExecutionRequest).where(
                ExecutionRequest.tenant_id == tenant_id,
                ExecutionRequest.account_scope == account_scope,
                ExecutionRequest.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            raise ExecutionBlockedError(
                f"Execution block: duplicate idempotency key already recorded with status {existing.status}."
            )

        request = ExecutionRequest(
            tenant_id=tenant_id,
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
            signal_symbol=snapshot.signal_symbol,
            execution_symbol=snapshot.execution_symbol,
            action=action,
            strategy_config_id=getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None),
            status="PENDING",
        )
        db.add(request)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ExecutionBlockedError("Execution block: duplicate idempotency key already recorded.") from exc
        db.refresh(request)
        return request

    def _complete_execution_request(
        self,
        db: Session,
        request: ExecutionRequest,
        status: str,
        broker_order_id: str | None = None,
        error: str | None = None,
    ) -> None:
        request.status = status
        request.broker_order_id = broker_order_id
        request.error = error[:255] if error else None
        request.completed_at = datetime.now(UTC)
        db.add(request)
        db.commit()
        db.refresh(request)

    async def _reconciliation_block_reason(self, db: Session, snapshot: MarketSnapshot) -> str | None:
        if not self.settings.can_place_live_orders:
            return None

        broker_position = Decimal(str(await self._get_authoritative_live_position_quantity(snapshot.execution_symbol)))

        # Strict replay/idempotency policy: never re-enter BUY while a live position is already open.
        if (
            self.settings.strict_no_reentry_enabled
            and snapshot.suggested_action == "BUY"
            and broker_position != Decimal("0")
        ):
            return (
                "Execution block: active broker position already open; "
                "strict idempotency policy prevents duplicate re-entry."
            )

        if snapshot.suggested_action == "SELL" and broker_position <= 0:
            return "Execution block: broker reports no free balance to sell."

        return None

    async def _enforced_risk_block_reason(self, snapshot: MarketSnapshot) -> str | None:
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

    async def _current_portfolio_exposure_quote(self, snapshot: MarketSnapshot) -> float:
        if self.settings.effective_execution_provider == "mt5" and len(self.settings.effective_mt5_symbols) > 1:
            symbols = self.settings.effective_mt5_symbols
        else:
            symbols = [snapshot.execution_symbol]
        total = 0.0
        for symbol in symbols:
            quantity = float(await self._get_authoritative_live_position_quantity(symbol))
            if quantity <= 0:
                continue
            price = snapshot.latest_price if symbol == snapshot.execution_symbol else await self._latest_price_for_symbol(symbol)
            total += abs(quantity) * price
        return total

    async def _count_open_positions(self, snapshot: MarketSnapshot) -> int:
        if self.settings.effective_execution_provider == "mt5" and len(self.settings.effective_mt5_symbols) > 1:
            symbols = self.settings.effective_mt5_symbols
        else:
            symbols = [snapshot.execution_symbol]
        count = 0
        for symbol in symbols:
            quantity = float(await self._get_authoritative_live_position_quantity(symbol))
            if quantity > 0:
                count += 1
        return count

    async def _market_guard_block_reason(self, snapshot: MarketSnapshot) -> str | None:
        max_spread_pct = float(self.settings.risk_max_spread_pct)
        max_slippage_pct = float(self.settings.risk_max_slippage_pct)
        if max_spread_pct <= 0 and max_slippage_pct <= 0:
            return None

        market_state: dict[str, float]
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

    async def _execution_block_reason(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> str | None:
        reason = await self._evaluate_execution_block_reason(db, snapshot, request_id=request_id, scope=scope)
        decision = self.central_risk.from_block_reason(reason)
        self.central_risk.persist(
            db,
            account_scope=self._current_execution_account_scope(),
            execution_symbol=snapshot.execution_symbol,
            action=snapshot.suggested_action,
            decision=decision,
        )
        return reason

    async def _evaluate_execution_block_reason(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> str | None:
        if snapshot.suggested_action not in {"BUY", "SELL"}:
            return None

        # Per-pair auto-trade toggle (BUY only).
        if snapshot.suggested_action == "BUY" and not self.is_auto_trade_symbol_enabled(snapshot.execution_symbol):
            return f"Auto trading disabled for {snapshot.execution_symbol}."

        # Advanced per-account auto-trading toggle and session schedule (BUY only).
        if snapshot.suggested_action == "BUY":
            from app.services.risk_overrides import RiskOverrideService

            if not RiskOverrideService.auto_trading_allowed(self.settings):
                return "Auto trading is disabled by the account schedule."

        # Signal engine veto.
        veto = self._signal_engine_block_reason(snapshot)
        if veto:
            return veto

        # Single-user desktop installs still execute as the reserved "local" tenant.
        # Tenant HTTP paths pass an explicit scope; this fallback exists only for the
        # local/desktop process and never resolves another tenant's identity.
        if scope is None:
            scope = TenantScope(tenant_id="local")
        tenant_id = scope.tenant_id

        emergency_reason = self.emergency_stop.entry_block_reason(db, snapshot.suggested_action, scope)
        if emergency_reason:
            return emergency_reason

        runtime_state = db.scalar(
            select(TenantRuntimeState).where(TenantRuntimeState.tenant_id == tenant_id)
        )
        if runtime_state is not None and runtime_state.emergency_halt_enabled:
            return "Risk block: tenant runtime emergency halt is active."

        account_scope = self._current_execution_account_scope()

        # Credit gates apply to entries (BUY) only. Exits are always free.
        if snapshot.suggested_action == "BUY":
            signal_credit = cost_for("signal_process")
            if bucket_row(db, scope, signal_credit.bucket) is not None:
                if balance(db, scope, signal_credit.bucket) < signal_credit.cost:
                    return "Credit block: insufficient trading credits for signal processing."

            if self.settings.can_place_live_orders and self.settings.live_trading_enabled:
                live_credit = cost_for("live_order_submit")
                if bucket_row(db, scope, live_credit.bucket) is not None:
                    if balance(db, scope, live_credit.bucket) < live_credit.cost:
                        return "Credit block: insufficient trading credits for live order submission."

        pending = self._pending_execution_request(
            db, snapshot.execution_symbol, account_scope=account_scope, tenant_id=tenant_id
        )
        if pending is not None:
            return (
                f"Execution block: pending request {pending.client_order_id} for "
                f"{snapshot.execution_symbol} requires reconciliation."
            )

        idempotency_key = self._build_idempotency_key(
            snapshot, snapshot.suggested_action, request_id=request_id, tenant_id=tenant_id
        )
        existing = db.scalar(
            select(ExecutionRequest).where(
                ExecutionRequest.tenant_id == tenant_id,
                ExecutionRequest.account_scope == account_scope,
                ExecutionRequest.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return f"Execution block: duplicate idempotency key already recorded with status {existing.status}."

        min_seconds_between = int(self.settings.risk_min_seconds_between_trades)
        if min_seconds_between > 0 and snapshot.suggested_action == "BUY":
            latest_trade = db.scalar(
                select(Trade)
                .where(
                    Trade.tenant_id == tenant_id,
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

        if not self.settings.can_place_live_orders:
            return None
        if not self.settings.live_trading_enabled:
            return "Execution block: live trading is disarmed."

        if snapshot.suggested_action == "BUY":
            if self.settings.effective_execution_provider == "mt5":
                account = await self.mt5.get_account_info()
                equity = float(account.get("equity") or account.get("balance") or 0.0)
            else:
                equity = await self._estimate_equity(snapshot)
            ledger_reason = self.risk_ledger.evaluate_entry(
                db,
                scope,
                account_scope=account_scope,
                equity=equity,
                settings=self.settings,
            )
            if ledger_reason:
                return ledger_reason

        symbol_toggle_reason = self._mt5_live_order_toggle_block_reason(
            snapshot.execution_symbol,
            snapshot.suggested_action,
        )
        if symbol_toggle_reason:
            return symbol_toggle_reason

        mt5_limit_reason = await self._mt5_active_positions_block_reason(snapshot)
        if mt5_limit_reason:
            return mt5_limit_reason

        reconcile_reason = await self._reconciliation_block_reason(db, snapshot)
        if reconcile_reason:
            return reconcile_reason

        portfolio_reason = await self._portfolio_risk_block_reason(db, snapshot)
        if portfolio_reason:
            return portfolio_reason

        enforced_risk_reason = await self._enforced_risk_block_reason(snapshot)
        if enforced_risk_reason:
            return enforced_risk_reason

        # Position-reducing exits bypass entry-only drawdown and spread gates.
        # Broker stops remain authoritative, while idempotency and reconciliation
        # checks above still protect against duplicated or ambiguous closes.
        if snapshot.suggested_action == "SELL":
            return None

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

    async def _mt5_active_positions_block_reason(self, snapshot: MarketSnapshot) -> str | None:
        # Account-wide MT5 cap: block opening new entries once active positions hit limit.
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

    async def _portfolio_risk_block_reason(self, db: Session, snapshot: MarketSnapshot) -> str | None:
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
        if snapshot.execution_symbol not in returns_map:
            return None

        # Correlation cap applies when the current signal can increase gross exposure.
        if corr_cap > 0 and snapshot.suggested_action == "BUY":
            target_returns = returns_map.get(snapshot.execution_symbol, [])
            if len(target_returns) >= 5:
                for symbol in active_symbols:
                    if symbol == snapshot.execution_symbol:
                        continue
                    corr = self._pearson_corr(target_returns, returns_map.get(symbol, []))
                    if corr is not None and abs(corr) > corr_cap:
                        return (
                            "Risk block: correlation cap exceeded for "
                            f"{snapshot.execution_symbol} vs {symbol} ({corr:.2f} > {corr_cap:.2f})."
                        )

        portfolio_returns = self._build_portfolio_return_series(exposure_map, returns_map)
        if len(portfolio_returns) < 10:
            return None

        confidence = min(max(float(self.settings.risk_var_confidence), 0.5), 0.999)
        var_pct, es_pct = self._portfolio_loss_metrics(portfolio_returns, confidence)

        if marginal_var_limit > 0 and snapshot.suggested_action == "BUY":
            current_returns = self._build_portfolio_return_series(current_exposure_map, returns_map)
            if len(current_returns) >= 10:
                current_var_pct, _ = self._portfolio_loss_metrics(current_returns, confidence)
                marginal_var_pct = var_pct - current_var_pct
                if marginal_var_pct > marginal_var_limit:
                    return (
                        "Risk block: marginal portfolio contribution increases VaR by "
                        f"{marginal_var_pct:.2f}% above limit {marginal_var_limit:.2f}%."
                    )

        if var_limit > 0 and var_pct > var_limit:
            return f"Risk block: portfolio VaR {var_pct:.2f}% exceeds limit {var_limit:.2f}%"
        if es_limit > 0 and es_pct > es_limit:
            return f"Risk block: portfolio ES {es_pct:.2f}% exceeds limit {es_limit:.2f}%"

        return None

    async def _build_portfolio_exposure_map(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        *,
        project_action: bool = True,
    ) -> dict[str, float]:
        symbols: list[str]
        if (
            self.settings.effective_execution_provider == "mt5"
            and len(self.settings.effective_mt5_symbols) > 1
        ):
            symbols = list(self.settings.effective_mt5_symbols)
        else:
            symbols = [snapshot.execution_symbol]

        exposures: dict[str, float] = {}
        for symbol in symbols:
            if symbol == snapshot.execution_symbol:
                latest_price = snapshot.latest_price
            else:
                latest_price = await self._latest_price_for_symbol(symbol)

            signal_symbol = self._get_signal_symbol(symbol)
            quantity = abs(self.get_position_quantity_for_symbol(db, signal_symbol))
            exposures[symbol] = max(0.0, quantity * latest_price)

        # Project impact of the pending action for conservative pre-trade checks.
        if project_action and snapshot.suggested_action == "BUY":
            exposures[snapshot.execution_symbol] = exposures.get(snapshot.execution_symbol, 0.0) + float(
                self.settings.trade_amount_usdt
            )
        elif project_action and snapshot.suggested_action == "SELL":
            exposures[snapshot.execution_symbol] = max(
                0.0,
                exposures.get(snapshot.execution_symbol, 0.0) - (snapshot.position_quantity * snapshot.latest_price),
            )

        return exposures

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        errors: list[str] = []
        for provider, candidate_symbol, client in self._market_data_candidates(symbol_override=symbol):
            try:
                klines = await client.get_klines(
                    symbol=candidate_symbol,
                    interval=self.settings.effective_strategy_candle_interval,
                    limit=2,
                )
                return float(klines[-1][4])
            except Exception as exc:
                detail = str(exc).strip() or exc.__class__.__name__
                errors.append(f"{provider}: {detail}")
        raise RuntimeError(" | ".join(errors) or f"Unable to fetch latest price for {symbol}")

    async def run_fvg_sell_setup_cycle(self, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        """Check all pairs for the FVG sell setup and return matches."""
        if symbols is None:
            symbols = list(self.settings.effective_mt5_symbols or [])
        out: list[dict[str, Any]] = []
        for sym in symbols:
            try:
                setup = await self.check_fvg_sell_setup(sym)
            except Exception:
                setup = False
            out.append({"symbol": sym, "setup": bool(setup)})
        return out

    async def close_paper_position(
        self,
        db: Session,
        scope: TenantScope,
        account_id: int,
        symbol: str,
    ) -> dict[str, Any]:
        from app.models.trading import Trade
        from app.services.paper_ledger import PaperLedgerService, PaperLedgerError
        from sqlalchemy import select
        ledger = PaperLedgerService()
        account = ledger.get_account(db, scope, account_id)
        # Find the open paper BUY trade for this account's config.
        open_trade = db.scalar(
            select(Trade)
            .where(
                Trade.tenant_id == scope.tenant_id,
                Trade.strategy_config_id == account.strategy_config_id,
                Trade.side == "BUY",
                Trade.is_dry_run.is_(True),
                Trade.status.in_(["FILLED", "SIMULATED"]),
            )
            .order_by(Trade.created_at.asc(), Trade.id.asc())
        )
        if open_trade is None:
            return {"closed": False, "reason": "No open paper position.", "account": ledger.serialize_account(account)}
        trade_symbol = str(open_trade.symbol or symbol or "").strip()
        # Fetch current price.
        try:
            candles = await self.get_market_candles(
                trade_symbol, self.settings.effective_strategy_candle_interval, limit=2, provider_aware=True
            )
        except Exception as exc:
            return {"closed": False, "reason": f"Could not fetch price: {exc}"}
        if not candles:
            return {"closed": False, "reason": f"No price data available for {trade_symbol}."}
        try:
            mid_price = float(candles[-1]["close"])
        except (TypeError, ValueError, IndexError) as exc:
            return {"closed": False, "reason": f"No price data available for {trade_symbol}."}
        price = paper_fill_price(mid_price, "SELL", self.settings).price
        qty = float(open_trade.quantity)
        entry = float(open_trade.fill_price or open_trade.price)
        fee = float(price * qty * float(self.settings.fee_rate))
        buy_fee = float(open_trade.fee_amount or 0.0)
        realized = (price - entry) * qty - buy_fee - fee
        swap = paper_swap(
            open_trade.created_at,
            datetime.now(UTC),
            float(price * qty),
            self.settings,
        )
        sell = Trade(
            tenant_id=scope.tenant_id,
            symbol=trade_symbol,
            signal_symbol=symbol,
            execution_symbol=symbol,
            side="SELL",
            quantity=qty,
            price=price,
            quote_amount=price * qty,
            rsi_value=float(open_trade.rsi_value or 0.0),
            signal="SELL",
            status="FILLED",
            is_dry_run=True,
            strategy_config_id=account.strategy_config_id,
            realized_pnl=realized,
            fee_amount=fee,
            notes="Manual paper close",
        )
        db.add(sell)
        db.commit()
        db.refresh(sell)
        booked = ledger.record_trade_result(
            db,
            scope,
            account_id,
            realized_pnl=realized + fee,
            commission=fee,
            swap=swap,
            trade_id=sell.id,
        )
        return {"closed": True, "trade": {"id": sell.id, "price": price, "quantity": qty, "realized_pnl": realized}, "account": booked["account"], "entries": booked["entries"]}

    async def check_fvg_sell_setup(self, symbol: str, news_events: list[Any] | None = None) -> bool:
        from app.domain.strategy.fvg_sell_setup import detect
        from app.services.news_calendar import NewsCalendarService
        from datetime import datetime, timezone
        try:
            c4 = await self.get_market_candles(symbol, "4h", limit=100)
            c15 = await self.get_market_candles(symbol, "15m", limit=100)
        except Exception:
            return False
        if news_events is None:
            svc = NewsCalendarService(self.settings)
            news_events = svc.events()
        return detect(c4, c15, datetime.now(timezone.utc), news_events)

    async def get_market_candles(
        self, symbol: str, interval: str, limit: int = 200,
        *, provider_aware: bool = False,
    ) -> list[dict[str, Any]]:
        """Fetch OHLC candles for a symbol from the first working market-data provider."""
        errors: list[str] = []
        for provider, candidate_symbol, client in self._market_data_candidates(
            symbol_override=symbol, provider_aware=provider_aware,
        ):
            try:
                klines = await client.get_klines(
                    symbol=candidate_symbol, interval=interval, limit=limit
                )
                out: list[dict[str, Any]] = []
                for row in klines:
                    if not isinstance(row, (list, tuple)) or len(row) < 6:
                        continue
                    ts = int(row[0])
                    if ts > 10_000_000_000:
                        ts = ts // 1000
                    if provider == "coinbase":
                        open_p = float(row[3])
                        high_p = float(row[2])
                        low_p = float(row[1])
                        close_p = float(row[4])
                        volume = float(row[5])
                    else:
                        open_p = float(row[1])
                        high_p = float(row[2])
                        low_p = float(row[3])
                        close_p = float(row[4])
                        volume = float(row[5])
                    out.append(
                        {
                            "time": ts,
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "close": close_p,
                            "volume": volume,
                        }
                    )
                if out:
                    return out
            except Exception as exc:
                errors.append(
                    f"{provider}: {str(exc).strip() or exc.__class__.__name__}"
                )
        raise RuntimeError(" | ".join(errors) or f"Unable to fetch candles for {symbol}")

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        returns_map: dict[str, list[float]] = {}
        for symbol in symbols:
            prices: list[float] | None = None
            for provider, candidate_symbol, client in self._market_data_candidates(symbol_override=symbol):
                try:
                    klines = await client.get_klines(
                        symbol=candidate_symbol,
                        interval=self.settings.effective_strategy_candle_interval,
                        limit=lookback,
                    )
                    prices = [float(item[4]) for item in klines]
                    break
                except Exception:
                    continue
            if not prices or len(prices) < 3:
                continue
            returns = [((curr / prev) - 1.0) for prev, curr in zip(prices[:-1], prices[1:]) if prev > 0]
            if len(returns) >= 2:
                returns_map[symbol] = returns
        return returns_map

    def _build_portfolio_return_series(
        self,
        exposure_map: dict[str, float],
        returns_map: dict[str, list[float]],
    ) -> list[float]:
        supported = [(symbol, notional) for symbol, notional in exposure_map.items() if symbol in returns_map and notional > 0]
        if not supported:
            return []
        min_len = min(len(returns_map[symbol]) for symbol, _ in supported)
        if min_len < 2:
            return []

        total_notional = sum(notional for _, notional in supported)
        if total_notional <= 0:
            return []

        weighted: list[float] = []
        for index in range(-min_len, 0):
            portfolio_return = 0.0
            for symbol, notional in supported:
                weight = notional / total_notional
                portfolio_return += returns_map[symbol][index] * weight
            weighted.append(portfolio_return)
        return weighted

    def _portfolio_loss_metrics(self, portfolio_returns: list[float], confidence: float) -> tuple[float, float]:
        losses = sorted(max(0.0, -value) for value in portfolio_returns)
        if not losses:
            return 0.0, 0.0

        quantile_index = min(len(losses) - 1, max(0, int(confidence * (len(losses) - 1))))
        var = losses[quantile_index]
        tail = [loss for loss in losses if loss >= var]
        es = mean(tail) if tail else var
        return var * 100.0, es * 100.0

    def _pearson_corr(self, left: list[float], right: list[float]) -> float | None:
        size = min(len(left), len(right))
        if size < 2:
            return None
        xs = left[-size:]
        ys = right[-size:]
        mean_x = sum(xs) / size
        mean_y = sum(ys) / size
        num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        den_left = sum((x - mean_x) ** 2 for x in xs) ** 0.5
        den_right = sum((y - mean_y) ** 2 for y in ys) ** 0.5
        denom = den_left * den_right
        if denom <= 0:
            return None
        return num / denom

    async def run_startup_self_check(self, db: Session) -> dict[str, Any]:
        self.settings.validate_live_trading_configuration()

        pending = db.scalar(
            select(func.count()).select_from(ExecutionRequest).where(ExecutionRequest.status == "PENDING")
        )
        if pending:
            raise RuntimeError("Startup self-check failed: pending execution requests require reconciliation.")

        providers_checked: list[str] = []
        for provider, candidate_symbol, client in self._market_data_candidates():
            try:
                await client.get_klines(
                    symbol=candidate_symbol,
                    interval=self.settings.effective_strategy_candle_interval,
                    limit=max(2, min(self.settings.candle_limit, 5)),
                )
                providers_checked.append(provider)
                break
            except Exception:
                continue

        if not providers_checked:
            raise RuntimeError("Startup self-check failed: could not fetch market data from any configured provider.")

        result: dict[str, Any] = {
            "market_data_provider": providers_checked[0],
            "execution_provider": self.settings.effective_execution_provider,
            "live_trading_enabled": self.settings.live_trading_enabled,
        }

        if self.settings.can_place_live_orders:
            if self.settings.effective_execution_provider == "binance":
                await self.binance.get_account_info()
                await self.binance.get_exchange_info(self.settings.trading_symbol)
            else:
                await self.mt5.get_account_info()
                await self.mt5.get_exchange_info(self.settings.mt5_symbol)
                mt5_ready = await self.mt5.check_auto_execution_ready(self.settings.mt5_symbol)
                result["mt5_auto_execution_check"] = mt5_ready
                if not bool(mt5_ready.get("ready", False)):
                    if self._is_mt5_readiness_na(mt5_ready):
                        result["mt5_auto_execution_check_ignored"] = True
                        return result
                    raise RuntimeError(
                        "Startup self-check failed: MT5 auto execution is not ready "
                        f"for {self.settings.mt5_symbol}."
                    )

        return result

    def _get_market_data_client(self, provider: str) -> Any:
        if provider == "binance":
            return self.binance
        if provider in self._market_data_clients:
            return self._market_data_clients[provider]
        if self._market_data_client and self.settings.effective_market_data_provider == provider:
            return self._market_data_client
        if provider == "exness":
            self._market_data_clients.setdefault("exness", ExnessMarketDataClient(self.settings))
            return self._market_data_clients["exness"]
        if provider == "coinbase":
            self._market_data_clients.setdefault("coinbase", CoinbaseMarketDataClient(self.settings))
            return self._market_data_clients["coinbase"]
        if provider == "kraken":
            self._market_data_clients.setdefault("kraken", KrakenMarketDataClient(self.settings))
            return self._market_data_clients["kraken"]
        if provider == "okx":
            self._market_data_clients.setdefault("okx", OkxMarketDataClient(self.settings))
            return self._market_data_clients["okx"]
        if provider == "mt5":
            return self.mt5
        raise ValueError(f"Unsupported market data provider: {provider}")

    def _get_market_data_symbol_for_provider(self, provider: str, symbol_override: str | None = None, provider_aware: bool = False) -> str:
        # Pick the pair name to request from this provider.
        # Without provider_aware, keep the legacy per-provider default so a
        # configured MT5 broker symbol still wins for MT5 market data.
        if not provider_aware:
            if symbol_override:
                return symbol_override
            if provider == "mt5":
                return self.settings.mt5_symbol or self.settings.trading_symbol or PUBLIC_FALLBACK_SYMBOL
            if self.settings.market_data_symbol:
                return self.settings.market_data_symbol
            if provider == "coinbase":
                return _to_coinbase_product_id(self.settings.trading_symbol)
            if provider == "kraken":
                return _to_kraken_symbol(self.settings.trading_symbol)
            if provider == "okx":
                return _to_dash_symbol(self.settings.trading_symbol)
            return self.settings.trading_symbol or PUBLIC_FALLBACK_SYMBOL
        # With provider_aware, keep the requested pair and write its name the
        # way this provider expects. Do not swap in the configured MT5 symbol:
        # a request for BTCUSDT must not return EURUSDz data.
        base = (
            symbol_override
            or self.settings.market_data_symbol
            or self.settings.trading_symbol
            or PUBLIC_FALLBACK_SYMBOL
        )
        if provider != "mt5" and len(base) > 1 and base[-1] in "zZ":
            # Brokers such as MT5 add a suffix to the pair name (EURUSDz).
            # Public data providers use the plain pair name (EURUSD).
            plain = base[:-1]
            if plain.endswith(("USDT", "USDC", "USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF")):
                base = plain
        if provider == "coinbase":
            return _to_coinbase_product_id(base)
        if provider == "kraken":
            return _to_kraken_symbol(base)
        if provider == "okx":
            return _to_dash_symbol(base)
        return base

    def _market_data_candidates(self, symbol_override: str | None = None, provider_aware: bool = False) -> list[tuple[str, str, Any]]:
        provider = self.settings.effective_market_data_provider
        if provider == "auto":
            priority = self.settings.auto_market_data_priority
            candidates: list[tuple[str, str, Any]] = []
            for item in priority:
                candidates.append(
                    (item, self._get_market_data_symbol_for_provider(item, symbol_override, provider_aware), self._get_market_data_client(item))
                )
            return candidates
        return [
            (provider, self._get_market_data_symbol_for_provider(provider, symbol_override, provider_aware), self._get_market_data_client(provider))
        ]

    def _extract_series(self, klines: list[list[Any]]) -> dict[str, list[float]]:
        timestamps = [int(item[0]) for item in klines]
        closes = [float(item[4]) for item in klines]
        highs = [float(item[2]) for item in klines]
        lows = [float(item[3]) for item in klines]
        volumes = [float(item[5]) for item in klines]
        opens = [float(item[1]) for item in klines]
        return {"timestamps": timestamps, "opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}

    async def build_snapshot_for_symbol(self, db: Session, market_data_symbol: str) -> MarketSnapshot:
        return await self._build_snapshot(db, symbol_override=market_data_symbol)

    async def build_snapshot_with_runtime_settings(
        self,
        db: Session,
        runtime_settings: Settings,
        market_data_symbol: str | None = None,
    ) -> MarketSnapshot:
        preview_service = TradingService(runtime_settings)
        if market_data_symbol:
            return await preview_service.build_snapshot_for_symbol(db, market_data_symbol)
        return await preview_service.build_snapshot(db)

    async def build_snapshot(self, db: Session) -> MarketSnapshot:
        return await self._build_snapshot(db)

    def _engine_accepts_kwarg(self, name: str) -> bool:
        try:
            parameters = inspect.signature(self.strategy_engine.evaluate).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(
            item.kind == inspect.Parameter.VAR_KEYWORD or item.name == name
            for item in parameters
        )

    async def _resolve_htf_trend(self, client: Any, symbol: str) -> str:
        """Read 4H and 1D EMA stacks and require both to agree. Closed bars only."""
        trends: list[str] = []
        for interval in ("4h", "1d"):
            try:
                klines = await client.get_klines(symbol=symbol, interval=interval, limit=120)
            except Exception:
                return "none"
            trends.append(_ema_stack_trend_from_closes(_closed_closes_from_klines(klines)))
        if all(item == "up" for item in trends):
            return "up"
        if all(item == "down" for item in trends):
            return "down"
        return "none"

    def _load_auto_trade_disabled(self) -> None:
        try:
            import json

            path = self._auto_trade_state_path
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                self._auto_trade_disabled_symbols = set(data.get("disabled", []) or [])
        except Exception:
            self._auto_trade_disabled_symbols = set()

    def _save_auto_trade_disabled(self) -> None:
        try:
            import json

            self._auto_trade_state_path.parent.mkdir(parents=True, exist_ok=True)
            self._auto_trade_state_path.write_text(
                json.dumps({"disabled": sorted(self._auto_trade_disabled_symbols)}), encoding="utf-8"
            )
        except Exception:
            pass

    def set_auto_trade_symbol_enabled(self, symbol: str, enabled: bool) -> dict[str, Any]:
        sym = str(symbol).strip()
        available = self.get_available_execution_symbols()
        if sym not in available:
            raise ValueError(f"Unknown execution symbol: {sym}")
        if enabled:
            self._auto_trade_disabled_symbols.discard(sym)
        else:
            self._auto_trade_disabled_symbols.add(sym)
        self._save_auto_trade_disabled()
        return {"symbol": sym, "enabled": bool(enabled)}

    def is_auto_trade_symbol_enabled(self, symbol: str) -> bool:
        return str(symbol).strip() not in self._auto_trade_disabled_symbols

    def _auto_trade_block_reason(self, symbol: str, action: str) -> str | None:
        sym = str(symbol).strip()
        if str(action).upper() != "BUY":
            return None
        if self.is_auto_trade_symbol_enabled(sym):
            return None
        return f"Auto trading disabled for {sym}."

    def get_auto_trade_toggle_states(self) -> list[dict[str, Any]]:
        return [
            {"symbol": s, "enabled": self.is_auto_trade_symbol_enabled(s)}
            for s in self.get_available_execution_symbols()
        ]

    def _signal_engine_block_reason(self, snapshot: MarketSnapshot) -> str | None:
        direction = str(getattr(snapshot, "signal_engine_direction", "none") or "none")
        confidence = float(getattr(snapshot, "signal_engine_confidence", 0.0) or 0.0)
        if direction == "none":
            return None
        action = str(getattr(snapshot, "suggested_action", "HOLD") or "HOLD").upper()
        reason: str | None = None
        if direction == "flat":
            if action in {"BUY", "SELL"}:
                reason = f"Signal engine abstains (confidence {confidence:.2f})."
        elif direction == "long" and action == "SELL":
            reason = "Signal engine (long) blocks SELL."
        elif direction == "short" and action == "BUY":
            reason = "Signal engine (short) blocks BUY."
        if reason is None:
            return None
        if bool(getattr(self.settings, "signal_engine_shadow_mode", False)):
            logging.getLogger("signal_engine.shadow").info("Shadow veto would block %s: %s", action, reason)
            return None
        return reason

    async def _build_snapshot(self, db: Session, symbol_override: str | None = None) -> MarketSnapshot:
        errors: list[str] = []
        selected_provider = self.settings.effective_market_data_provider
        market_data_symbol = symbol_override or self.settings.effective_market_data_symbol
        signal_symbol = self._get_signal_symbol(symbol_override)
        execution_symbol = self._get_execution_symbol(symbol_override)
        series: dict[str, list[float]] | None = None
        rules: SymbolRules | None = None
        selected_client: Any | None = None

        for provider, candidate_symbol, client in self._market_data_candidates(symbol_override=symbol_override):
            try:
                klines = await client.get_klines(
                    symbol=candidate_symbol,
                    interval=self.settings.effective_strategy_candle_interval,
                    limit=self.settings.candle_limit,
                )
                series = self._extract_series(klines)
                rules = await self._get_sizing_rules(
                    provider,
                    candidate_symbol,
                    client,
                    execution_symbol_override=symbol_override,
                )
                selected_provider = provider
                market_data_symbol = candidate_symbol
                selected_client = client
                break
            except Exception as exc:
                detail = str(exc).strip() or exc.__class__.__name__
                errors.append(f"{provider}: {detail}")

        if series is None or rules is None:
            raise RuntimeError(" | ".join(errors) or "No market data providers succeeded.")

        closes = series["closes"]
        latest_price = closes[-1]
        rsi = calculate_rsi(closes, self.settings.rsi_period)

        if self.settings.can_place_live_orders:
            position_quantity = await self._get_authoritative_live_position_quantity(execution_symbol)
        else:
            position_quantity = self._get_journal_position_quantity_for_symbol(db, signal_symbol)

        spread_pct: float | None = None
        if self.settings.effective_strategy_candle_interval == "1m":
            # A 1m scalp must know its cost. One extra broker read only on 1m.
            # Use the execution broker when it is MT5. Otherwise use the market
            # data provider that served the candles, so Binance-only setups work.
            spread_client = self.mt5
            if (
                self.settings.effective_execution_provider != "mt5"
                and selected_client is not None
                and hasattr(selected_client, "get_symbol_market_state")
            ):
                spread_client = selected_client
            try:
                state = await spread_client.get_symbol_market_state(execution_symbol)
                bid = float(state.get("bid") or 0.0)
                ask = float(state.get("ask") or 0.0)
                mid = (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0
                if mid > 0:
                    spread_pct = max(0.0, (ask - bid) / mid)
            except Exception:
                spread_pct = None

        timeframe = self.settings.effective_strategy_candle_interval
        evaluate_kwargs: dict[str, object] = {}
        if selected_client is not None and self._engine_accepts_kwarg("htf_trend"):
            evaluate_kwargs["htf_trend"] = await self._resolve_htf_trend(selected_client, market_data_symbol)
        if spread_pct is not None:
            evaluate_kwargs["spread_pct"] = spread_pct
            # The EV gate uses the live spread plus the configured slippage.
            evaluate_kwargs["cost_bps"] = (spread_pct * 10000.0) + max(
                0.0, float(self.settings.backtest_slippage_bps)
            )
        # Free macro snapshot (plan point 1). The latest row is shown in the
        # snapshot; the signal input is used only when the feed is enabled and
        # the row is fresh. A stale or missing row falls back to manual bias.
        macro_service = MacroDataService(self.settings)
        try:
            macro_latest = macro_service.latest(db)
        except Exception:
            macro_latest = None
        macro_enabled = bool(getattr(self.settings, "macro_bias_enabled", False))
        macro_is_fresh = macro_latest is not None and not macro_latest.get("stale_now") and not macro_latest.get("stale")
        macro_for_signal = macro_latest if (macro_enabled and macro_is_fresh) else None
        if macro_for_signal is not None:
            evaluate_kwargs["macro_bias"] = float(macro_for_signal.get("macro_bias") or 0.0)
            evaluate_kwargs["macro_bias_allowed"] = bool(macro_for_signal.get("macro_bias_allowed", True))
            evaluate_kwargs["macro_bias_available"] = True
        if self._engine_accepts_kwarg("tenant_id"):
            evaluate_kwargs["tenant_id"] = db.info.get("tenant_id") or "local"
        self._macro_snapshot_for_analysis = macro_latest if macro_enabled else None
        # Measured hit rate per strategy for this timeframe and regime. It is
        # all-or-nothing: the gate keeps mean confidence until every contributing
        # strategy has a full cell.
        probability_estimates: dict[str, object] = {}
        classifier = getattr(self.strategy_engine, "regime_classifier", None)
        active_names = list(getattr(self.strategy_engine, "active_strategy_names", []) or [])
        if classifier is not None and active_names:
            regime_hint = classifier.classify(series).label
            probability_estimates = self.strategy_calibrator.cell_estimates(
                db,
                timeframe=timeframe,
                regime=regime_hint,
                strategy_ids=active_names,
            )
            measured_probabilities = self.strategy_calibrator.gate_probabilities(
                probability_estimates, active_names
            )
            if measured_probabilities:
                evaluate_kwargs["p_hit_by_strategy"] = measured_probabilities
        # Signal engine evaluation (computed once).
        signal_hint = "none"
        signal_conf = 0.0
        try:
            candles = signal_candles_from_series(series)
            if candles is not None and self.signal_engine is not None:
                res = self.signal_engine.evaluate(candles, symbol=market_data_symbol)
                signal_hint = str(res.direction)
                signal_conf = float(res.confidence)
        except Exception:
            signal_hint = "none"
            signal_conf = 0.0
        self._last_signal_by_symbol[str(market_data_symbol)] = signal_hint
        self._last_signal_by_symbol[str(execution_symbol)] = signal_hint
        self._last_signal_confidence[str(market_data_symbol)] = signal_conf
        self._last_signal_confidence[str(execution_symbol)] = signal_conf
        if self._engine_accepts_kwarg("symbol"):
            evaluate_kwargs["symbol"] = market_data_symbol
        decision: StrategyDecision = self.strategy_engine.evaluate(series, timeframe, **evaluate_kwargs)
        strategy_vote_action = decision.action
        suggested_action = strategy_vote_action
        raw_strategy_weights = {
            item.name: round(float(getattr(item, "confidence", decision.confidence)), 4)
            for item in decision.selected_strategies
        }
        selected_strategy_ids = [item.name for item in decision.selected_strategies]
        selected_probabilities = self.strategy_calibrator.gate_probabilities(
            probability_estimates, selected_strategy_ids
        )
        if selected_probabilities:
            decision.confidence = round(
                self.strategy_calibrator.aggregate(selected_probabilities, raw_strategy_weights), 4
            )
        ml_probability_up: float | None = None
        ml_action: str | None = None
        pro_analysis_vote_action: str | None = None
        pro_analysis_final_action: str | None = None
        pro_analysis_gate_blocked = False
        pro_analysis_gate_reasons: list[str] = []
        pro_analysis_session_name: str | None = None
        pro_analysis_session_allowed = True
        pro_analysis_quality_gate_passed = True
        pro_analysis_rr: float | None = None

        if self.settings.ml_enabled:
            live_features = self.ml_service.build_live_features(
                series=series,
                confidence=decision.confidence,
                rsi=rsi,
                strategy_count=len(decision.selected_strategies),
            )
            ml_probability_up = self.ml_service.predict_up_probability(live_features)
            ml_action = self.ml_service.action_from_probability(
                ml_probability_up,
                buy_threshold=float(self.settings.ml_buy_probability_threshold),
                sell_threshold=float(self.settings.ml_sell_probability_threshold),
            )
            if ml_probability_up is not None:
                confirmation = float(self.settings.ml_confirmation_threshold)
                if self.settings.ml_override_strategy:
                    suggested_action = ml_action
                else:
                    if suggested_action == "BUY" and ml_probability_up < confirmation:
                        suggested_action = "HOLD"
                    elif suggested_action == "SELL" and ml_probability_up > (1.0 - confirmation):
                        suggested_action = "HOLD"

        if self._should_apply_pro_analysis_execution_plan(execution_symbol, selected_provider):
            try:
                plan = await self._generate_pro_analysis_execution_plan(execution_symbol)
            except Exception:
                plan = None
            if plan is not None:
                pro_analysis_vote_action = str(plan.get("weighted_vote_action", "HOLD")).upper()
                pro_analysis_final_action = str(plan.get("final_action", "HOLD")).upper()
                pro_analysis_session_name = str(plan.get("session_name", "") or "")
                pro_analysis_session_allowed = bool(plan.get("session_allowed", True))
                pro_analysis_quality_gate_passed = bool(plan.get("quality_gate_passed", True))
                pro_analysis_gate_reasons = [str(item) for item in (plan.get("quality_gate_reasons") or []) if str(item).strip()]

                trade_idea = plan.get("trade_idea") or {}
                rr_value = trade_idea.get("risk_to_reward_tp2")
                pro_analysis_rr = float(rr_value) if rr_value is not None else None

                if suggested_action in {"BUY", "SELL"}:
                    if pro_analysis_vote_action not in {"BUY", "SELL"}:
                        pro_analysis_gate_reasons.append("Upgraded multi-timeframe vote did not produce a directional bias.")
                    elif pro_analysis_vote_action != suggested_action:
                        pro_analysis_gate_reasons.append(
                            f"Upgraded multi-timeframe vote is {pro_analysis_vote_action}, which opposes the base signal {suggested_action}."
                        )
                    elif pro_analysis_final_action != suggested_action:
                        if not pro_analysis_gate_reasons:
                            pro_analysis_gate_reasons.append("Upgraded multi-timeframe quality gate rejected the setup.")
                    else:
                        if trade_idea.get("stop_loss") is not None:
                            decision.stop_loss = float(trade_idea["stop_loss"])
                        if trade_idea.get("take_profit_2") is not None:
                            decision.take_profit = float(trade_idea["take_profit_2"])

                    if pro_analysis_vote_action != suggested_action or pro_analysis_final_action != suggested_action:
                        suggested_action = "HOLD"
                        pro_analysis_gate_blocked = True
                        pro_analysis_quality_gate_passed = False

        # Strategy-path session filter and news stand-aside (plan point 6).
        from datetime import datetime, timezone
        _now_utc = datetime.now(timezone.utc)
        strategy_session_allowed = True
        strategy_session_name: str | None = None
        if bool(getattr(self.settings, "strategy_session_filter_enabled", False)):
            try:
                _sa = SessionAnalyzer(self.settings)
                _allowed, _name, _active = _sa.check_session_allowed(
                    str(getattr(self.settings, "pro_analysis_execution_trading_style", "DAY TRADING")),
                    as_of=_now_utc,
                    require_session_filter=True,
                    disable_overlap=bool(getattr(self.settings, "strategy_session_disable_overlap", False)),
                )
                strategy_session_allowed = bool(_allowed)
                strategy_session_name = str(_name)
            except Exception:
                strategy_session_allowed = True
        news_stand_aside_blocked = False
        news_stand_aside_reason: str | None = None
        if bool(getattr(self.settings, "news_stand_aside_enabled", False)):
            try:
                _nc = NewsCalendarService(self.settings, db=db)
                _blocked, _reason, _event = _nc.stand_aside(_now_utc)
                news_stand_aside_blocked = bool(_blocked)
                news_stand_aside_reason = _reason
            except Exception:
                news_stand_aside_blocked = False
                news_stand_aside_reason = None
        news_allowed = not news_stand_aside_blocked

        last_candle_open_time = series["timestamps"][-1] if series.get("timestamps") else None
        candle_close_gate_enabled = bool(self.settings.strict_candle_close_enabled)
        seconds_until_candle_close = self._seconds_until_candle_close(last_candle_open_time)
        candle_closed = not (
            candle_close_gate_enabled
            and seconds_until_candle_close is not None
            and seconds_until_candle_close > 0
        )
        pre_confidence_action = suggested_action
        pre_candle_close_action = suggested_action
        confidence_gate_threshold = self._confidence_threshold_for_action(pre_confidence_action)
        policy_result = DecisionPolicy.evaluate(
            DecisionPolicyInput(
                action=suggested_action,
                confidence=float(decision.confidence),
                minimum_confidence=confidence_gate_threshold,
                position_quantity=position_quantity,
                candle_closed=candle_closed,
                session_allowed=(pro_analysis_session_allowed and strategy_session_allowed) if pro_analysis_vote_action is not None else strategy_session_allowed,
                news_allowed=news_allowed,
                quality_gate_passed=pro_analysis_quality_gate_passed,
            )
        )
        suggested_action = policy_result.action
        confidence_gate_blocked = "CONFIDENCE_BELOW_THRESHOLD" in policy_result.blocked_reasons
        candle_close_gate_blocked = "CANDLE_NOT_CLOSED" in policy_result.blocked_reasons

        intelligence_mode = None
        intelligence_context = None
        if bool(getattr(self.settings, "intelligence_enabled", False)):
            try:
                strategy_config = None
                config_id = getattr(self.settings, "strategy_config_id", None)
                if config_id is not None:
                    try:
                        from app.models import StrategyConfig

                        strategy_config = db.get(StrategyConfig, int(config_id))
                    except Exception:
                        strategy_config = None
                from app.services.intelligence import build_signal_context, resolve_intelligence_mode

                intelligence_mode = resolve_intelligence_mode(self.settings, strategy_config)
                if intelligence_mode is not None:
                    intelligence_context = build_signal_context(
                        db,
                        self.settings,
                        mode=intelligence_mode,
                        strategy_config=strategy_config,
                    )
            except Exception:
                intelligence_mode = None
                intelligence_context = None

        return MarketSnapshot(
            signal_symbol=signal_symbol,
            market_data_symbol=market_data_symbol,
            execution_symbol=execution_symbol,
            market_data_provider=selected_provider,
            strategy_config_id=getattr(self.settings, "strategy_config_id", None),
            strategy_config_track=getattr(self.settings, "strategy_config_track", "") or "",
            latest_price=latest_price,
            rsi=rsi,
            position_quantity=position_quantity,
            suggested_action=suggested_action,
            strategy_vote_action=strategy_vote_action,
            rules=rules,
            last_candle_open_time=last_candle_open_time,
            confidence=decision.confidence,
            stop_loss=decision.stop_loss,
            take_profit=decision.take_profit,
            regime=decision.regime,
            strategy_names=[item.name for item in decision.selected_strategies],
            strategy_details=[
                {
                    "name": item.name,
                    "action": item.action,
                    "confidence": item.confidence,
                    "entry_price": item.entry_price,
                    "stop_loss": item.stop_loss,
                    "take_profit": item.take_profit,
                    "entry_rule": item.entry_rule,
                    "exit_rule": item.exit_rule,
                }
                for item in decision.all_strategies
            ],
            strategy_weights=raw_strategy_weights,
            ml_probability_up=ml_probability_up,
            ml_action=ml_action,
            pre_candle_close_action=pre_candle_close_action,
            candle_close_gate_blocked=candle_close_gate_blocked,
            candle_close_gate_enabled=candle_close_gate_enabled,
            seconds_until_candle_close=seconds_until_candle_close,
            pre_confidence_action=pre_confidence_action,
            confidence_gate_blocked=confidence_gate_blocked,
            confidence_gate_threshold=confidence_gate_threshold,
            pro_analysis_vote_action=pro_analysis_vote_action,
            pro_analysis_final_action=pro_analysis_final_action,
            pro_analysis_gate_blocked=pro_analysis_gate_blocked,
            pro_analysis_gate_reasons=pro_analysis_gate_reasons,
            pro_analysis_session_name=pro_analysis_session_name,
            pro_analysis_session_allowed=pro_analysis_session_allowed,
            pro_analysis_quality_gate_passed=pro_analysis_quality_gate_passed,
            strategy_session_allowed=strategy_session_allowed,
            news_stand_aside=news_stand_aside_blocked,
            news_stand_aside_reason=news_stand_aside_reason,
            pro_analysis_rr=pro_analysis_rr,
            macro_bias=float((macro_latest or {}).get("macro_bias") or 0.0),
            macro_bias_allowed=bool((macro_latest or {}).get("macro_bias_allowed", True)),
            macro_bias_available=macro_for_signal is not None,
            macro_bias_source="macro" if macro_for_signal is not None else "",
            macro_as_of=str((macro_latest or {}).get("as_of") or "") or None,
            macro_stale=bool((macro_latest or {}).get("stale") or (macro_latest or {}).get("stale_now")),
            macro_proxy=str((macro_latest or {}).get("proxy_label") or ""),
            signal_engine_direction=signal_hint,
            signal_engine_confidence=signal_conf,
            intelligence_mode=intelligence_mode,
            intelligence_context=intelligence_context,
        )

    async def _get_authoritative_live_position_quantity(self, execution_symbol: str) -> float:
        if self.settings.effective_execution_provider == "mt5":
            # Always refresh from broker for live checks to avoid stale cache allowing replay buys.
            quantity = float(await self.mt5.get_open_position_volume(execution_symbol))
            self._broker_positions[execution_symbol] = quantity
            return quantity
        if execution_symbol in self._broker_positions:
            return float(self._broker_positions.get(execution_symbol, 0.0))
        if self.settings.effective_execution_provider == "binance":
            account = await self.binance.get_account_info()
            rules = await self.binance.get_exchange_info(execution_symbol)
            quantity = float(self._extract_free_balance(account, rules.base_asset))
            self._broker_positions[execution_symbol] = quantity
            return quantity
        return 0.0

    async def _resolve_mt5_long_position_to_close(self, execution_symbol: str) -> dict[str, Any]:
        positions = await self.mt5.get_open_positions(execution_symbol)
        if len(positions) != 1:
            raise ExecutionBlockedError(
                "Execution block: automatic MT5 exit requires exactly one broker position for the symbol; "
                "reconcile multiple or missing positions before retrying."
            )
        position = positions[0]
        direction = str(position.get("direction", "")).upper()
        raw_type = position.get("type")
        is_long = direction == "BUY" or (not direction and raw_type is not None and int(raw_type) == 0)
        ticket = int(position.get("ticket") or position.get("identifier") or 0)
        volume = float(position.get("volume") or 0.0)
        if not is_long or ticket <= 0 or volume <= 0:
            raise ExecutionBlockedError(
                "Execution block: SELL signal is an exit intent, but no unambiguous long MT5 position ticket was found."
            )
        return {**position, "ticket": ticket, "volume": volume, "direction": "BUY"}

    async def _get_sizing_rules(
        self,
        provider: str,
        market_data_symbol: str,
        client: Any,
        execution_symbol_override: str | None = None,
    ) -> SymbolRules:
        if self.settings.can_place_live_orders and self.settings.effective_execution_provider == "binance":
            return await self.binance.get_exchange_info(self.settings.trading_symbol)
        if self.settings.can_place_live_orders and self.settings.effective_execution_provider == "mt5":
            return await self.mt5.get_exchange_info(execution_symbol_override or self.settings.mt5_symbol)
        return await client.get_exchange_info(market_data_symbol)

    def get_position_quantity(self, db: Session) -> float:
        return self.get_position_quantity_for_symbol(db, self._get_signal_symbol())

    def get_position_quantity_for_symbol(self, db: Session, symbol: str) -> float:
        if self.settings.can_place_live_orders:
            execution_symbol = self._get_execution_symbol(symbol)
            return round(float(self._broker_positions.get(execution_symbol, 0.0)), 8)
        return self._get_journal_position_quantity_for_symbol(db, symbol)

    def _get_journal_position_quantity_for_symbol(self, db: Session, symbol: str) -> float:
        buy_quantity = db.scalar(
            select(func.coalesce(func.sum(Trade.quantity), 0.0)).where(
                func.coalesce(Trade.signal_symbol, Trade.symbol) == symbol,
                Trade.side == "BUY",
                Trade.status.in_(["FILLED", "SIMULATED"]),
            )
        )
        sell_quantity = db.scalar(
            select(func.coalesce(func.sum(Trade.quantity), 0.0)).where(
                func.coalesce(Trade.signal_symbol, Trade.symbol) == symbol,
                Trade.side == "SELL",
                Trade.status.in_(["FILLED", "SIMULATED"]),
            )
        )
        return round(float(buy_quantity or 0.0) - float(sell_quantity or 0.0), 8)

    def _resolve_trade_outcome_label(self, realized_pnl: float | None) -> str:
        if realized_pnl is None:
            return "OPEN"
        if realized_pnl > 0:
            return "PROFIT"
        if realized_pnl < 0:
            return "LOSS"
        return "BREAKEVEN"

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
        return TradeAccountingService.realized_pnl_for_sell(
            db,
            signal_symbol=signal_symbol,
            execution_symbol=execution_symbol,
            sell_quantity=sell_quantity,
            sell_quote_amount=sell_quote_amount,
            sell_fee_amount=sell_fee_amount,
            tenant_id=tenant_id,
        )

    def _build_cycle_result(self, snapshot: MarketSnapshot) -> dict[str, Any]:
        return {
            "symbol": snapshot.signal_symbol,
            "signal_symbol": snapshot.signal_symbol,
            "execution_symbol": snapshot.execution_symbol,
            "market_data_symbol": snapshot.market_data_symbol,
            "market_data_provider": snapshot.market_data_provider,
            "price": snapshot.latest_price,
            "rsi": snapshot.rsi,
            "action": snapshot.suggested_action,
            "strategy_vote_action": snapshot.strategy_vote_action,
            "confidence": snapshot.confidence,
            "regime": snapshot.regime,
            "strategy_config_id": getattr(snapshot, "strategy_config_id", None),
            "strategy_config_track": getattr(snapshot, "strategy_config_track", ""),
            "strategies": snapshot.strategy_names,
            "ml_probability_up": snapshot.ml_probability_up,
            "ml_action": snapshot.ml_action,
            "stop_loss": snapshot.stop_loss,
            "take_profit": snapshot.take_profit,
            "position_quantity": snapshot.position_quantity,
            "pre_candle_close_action": snapshot.pre_candle_close_action,
            "candle_close_gate_blocked": snapshot.candle_close_gate_blocked,
            "candle_close_gate_enabled": snapshot.candle_close_gate_enabled,
            "seconds_until_candle_close": snapshot.seconds_until_candle_close,
            "pre_confidence_action": snapshot.pre_confidence_action,
            "confidence_gate_blocked": snapshot.confidence_gate_blocked,
            "confidence_gate_threshold": snapshot.confidence_gate_threshold,
            "pro_analysis_vote_action": snapshot.pro_analysis_vote_action,
            "pro_analysis_final_action": snapshot.pro_analysis_final_action,
            "pro_analysis_gate_blocked": snapshot.pro_analysis_gate_blocked,
            "pro_analysis_gate_reasons": snapshot.pro_analysis_gate_reasons,
            "pro_analysis_session_name": snapshot.pro_analysis_session_name,
            "pro_analysis_session_allowed": snapshot.pro_analysis_session_allowed,
            "pro_analysis_quality_gate_passed": snapshot.pro_analysis_quality_gate_passed,
            "pro_analysis_rr": snapshot.pro_analysis_rr,
            "intelligence_mode": getattr(snapshot, "intelligence_mode", None),
            "intelligence_context": getattr(snapshot, "intelligence_context", None),
            "trade": None,
        }

    async def run_cycle_for_symbol(
        self,
        db: Session,
        symbol: str,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        snapshot = await self.build_snapshot_for_symbol(db, symbol)
        result = self._build_cycle_result(snapshot)

        # Fire any saved alert rules for this symbol/price/signal.
        try:
            from app.services import alert_rules as alert_rule_service

            alert_rule_service.check_price_rules_all_tenants(db, symbol, float(snapshot.latest_price or 0.0))
            alert_rule_service.check_signal_rules_all_tenants(
                db, symbol, str(snapshot.suggested_action or ""), float(snapshot.confidence or 0.0)
            )
        except Exception:
            pass

        if snapshot.suggested_action in {"BUY", "SELL"}:
            async with self._get_symbol_lock(snapshot.execution_symbol):
                block_reason = await self._execution_block_reason(db, snapshot, request_id=request_id, scope=scope)
                if block_reason:
                    result["execution_block"] = block_reason
                    return result

                try:
                    if snapshot.suggested_action == "BUY":
                        trade = await self._execute_buy(db, snapshot, request_id=request_id, scope=scope)
                        result["trade"] = trade_to_dict(trade)
                    elif snapshot.suggested_action == "SELL":
                        trade = await self._execute_sell(db, snapshot, request_id=request_id, scope=scope)
                        result["trade"] = trade_to_dict(trade)
                except ExecutionBlockedError as exc:
                    result["execution_block"] = str(exc)

        return result

    async def run_professional_analysis_execution(
        self,
        db: Session,
        symbol: str,
        account_size: float | None = None,
        risk_tolerance: str = "MEDIUM",
        trading_style: str = "DAY TRADING",
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        normalized_symbol = symbol.strip()
        if not normalized_symbol:
            raise ValueError("A symbol is required for professional analysis execution.")

        macro_snapshot = MacroDataService(self.settings).latest(db)
        service = ProfessionalAnalysisService(
            self.settings, self.mt5, self.strategy_engine, macro_snapshot=macro_snapshot
        )
        plan = await service.generate_execution_plan(
            symbol=normalized_symbol,
            account_size=account_size,
            risk_tolerance=risk_tolerance,
            trading_style=trading_style,
        )
        snapshot = await self.build_snapshot_for_symbol(db, normalized_symbol)
        forced_action = str(plan.get("final_action", "HOLD")).upper()
        weighted_vote_action = str(plan.get("weighted_vote_action", snapshot.strategy_vote_action or "HOLD")).upper()
        gate_reasons = [str(item) for item in plan.get("quality_gate_reasons", [])]
        trade_idea = plan.get("trade_idea") or {}
        execution_snapshot = replace(
            snapshot,
            suggested_action=forced_action,
            strategy_vote_action=weighted_vote_action,
            pro_analysis_vote_action=weighted_vote_action,
            pro_analysis_final_action=forced_action,
            pro_analysis_gate_blocked=bool(gate_reasons) or forced_action not in {"BUY", "SELL"},
            pro_analysis_gate_reasons=gate_reasons,
            pro_analysis_session_name=plan.get("session_name"),
            pro_analysis_session_allowed=bool(plan.get("session_allowed", True)),
            pro_analysis_quality_gate_passed=bool(plan.get("quality_gate_passed", False)),
            pro_analysis_rr=float(trade_idea.get("risk_to_reward_tp2", 0.0) or 0.0),
        )

        result = self._build_cycle_result(execution_snapshot)
        result["analysis_plan"] = plan
        result["requested_trading_style"] = trading_style
        result["requested_risk_tolerance"] = risk_tolerance

        if forced_action not in {"BUY", "SELL"}:
            result["execution_block"] = "; ".join(gate_reasons) if gate_reasons else "Professional analysis did not approve execution."
            return result

        async with self._get_symbol_lock(execution_snapshot.execution_symbol):
            block_reason = await self._execution_block_reason(db, execution_snapshot, request_id=request_id, scope=scope)
            if block_reason:
                result["execution_block"] = block_reason
                return result

            try:
                if forced_action == "BUY":
                    trade = await self._execute_buy(db, execution_snapshot, request_id=request_id, scope=scope)
                else:
                    trade = await self._execute_sell(db, execution_snapshot, request_id=request_id, scope=scope)
                result["trade"] = trade_to_dict(trade)
            except ExecutionBlockedError as exc:
                result["execution_block"] = str(exc)

        return result

    async def run_auto_cycle(self, db: Session, request_id: str | None = None) -> dict[str, Any]:
        # Existing positions are protected before the engine considers new risk.
        # Workers must never manage positions through an unscoped query, so iterate
        # the tenants that actually own open positions and reuse the tenant-scoped path.
        tenant_ids = list(
            db.scalars(
                select(PositionManagementState.tenant_id)
                .where(
                    PositionManagementState.stage.in_(["OPEN", "BREAK_EVEN", "PARTIAL_PROFIT"]),
                    PositionManagementState.tenant_id.is_not(None),
                )
                .distinct()
            )
        )
        for tenant_id in tenant_ids:
            if not tenant_id:
                continue
            await self.manage_open_positions(db, TenantScope(tenant_id=str(tenant_id)))
        await self._maybe_retrain_ml_model(db)
        # Calendar reminders for upcoming high-impact economic events.
        try:
            from app.services.intelligence.notifications import notify_high_impact_events

            notify_high_impact_events(db, self.settings)
        except Exception:
            pass
        # Auto-suspend setups with negative net expectancy (plan point 7).
        # Off by default; only runs when enabled.
        if bool(getattr(self.settings, "auto_suspend_enabled", False)):
            try:
                from app.models import StrategyTradeAttribution
                from app.services.setup_auto_suspend import SetupAutoSuspendService
                from app.services.strategy_governance import StrategyGovernanceService

                gov = getattr(self, "_strategy_governance", None)
                if gov is None:
                    gov = StrategyGovernanceService(self.settings)
                    self._strategy_governance = gov
                from app.services import push as push_service
                from app.services.operations import OperationsService

                operations = OperationsService()

                def _audit(tid: str, strategy_id: str, details: dict[str, Any]) -> None:
                    operations.record_event(
                        db,
                        TenantScope(tenant_id=tid),
                        category="STRATEGY_AUTO_SUSPEND",
                        severity="WARNING",
                        message=str(details.get("reason") or f"Auto-suspended {strategy_id}."),
                        actor="system:auto-suspend",
                        details={"strategy_id": strategy_id, **details},
                    )

                def _notify(tid: str, strategy_id: str, _reason: str) -> None:
                    push_service.queue(
                        db,
                        tenant_id=tid,
                        user_id=None,
                        category="STRATEGY_AUTO_SUSPEND",
                        severity="WARNING",
                        message=f"Strategy {strategy_id} was auto-suspended. Open Strategies for the reason.",
                        url_path="/ui/strategies",
                    )

                suspender = SetupAutoSuspendService(
                    self.settings, governance=gov, audit=_audit, notify=_notify
                )
                tenant_ids = list(
                    db.scalars(
                        select(StrategyTradeAttribution.tenant_id)
                        .where(StrategyTradeAttribution.status == "CLOSED")
                        .distinct()
                    )
                )
                for tenant_id in tenant_ids:
                    if tenant_id:
                        suspender.evaluate(db, tenant_id=str(tenant_id))
            except Exception:
                pass
        selected_symbols = self.get_selected_execution_symbols()
        legacy_scope = TenantScope(tenant_id="local", request_id=request_id)
        if (
            self.settings.effective_market_data_provider == "mt5"
            and self.settings.effective_execution_provider == "mt5"
        ):
            if not selected_symbols:
                return {
                    "mode": "multi-symbol",
                    "symbols": [],
                    "results": [],
                    "errors": {},
                    "message": "No execution symbols selected.",
                }
            if len(selected_symbols) > 1:
                results: list[dict[str, Any]] = []
                errors: dict[str, str] = {}
                for symbol in selected_symbols:
                    symbol_request_id = f"{request_id}:{symbol}" if request_id else None
                    try:
                        results.append(
                            await self.run_cycle_for_symbol(db, symbol, request_id=symbol_request_id, scope=legacy_scope)
                        )
                    except Exception as exc:
                        errors[symbol] = str(exc)
                return {
                    "mode": "multi-symbol",
                    "symbols": selected_symbols,
                    "results": results,
                    "errors": errors,
                }
            return await self.run_cycle_for_symbol(db, selected_symbols[0], request_id=request_id, scope=legacy_scope)

        return await self.run_cycle(db, request_id=request_id, scope=legacy_scope)

    async def _management_context(self, symbol: str, is_short: bool) -> tuple[float | None, bool]:
        """ATR and EMA20 trend-break read for open-position management, closed bars only."""
        want_atr = str(getattr(self.settings, "trailing_mode", "r") or "r").lower() == "atr"
        want_trend = bool(getattr(self.settings, "trend_break_exit_enabled", False))
        if not (want_atr or want_trend):
            return None, False
        closes: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        for _provider, candidate_symbol, client in self._market_data_candidates(symbol_override=symbol):
            try:
                klines = await client.get_klines(
                    symbol=candidate_symbol,
                    interval=self.settings.effective_strategy_candle_interval,
                    limit=80,
                )
            except Exception:
                continue
            closed = klines[:-1] if len(klines) > 1 else klines
            if not closed:
                continue
            highs = [float(item[2]) for item in closed]
            lows = [float(item[3]) for item in closed]
            closes = [float(item[4]) for item in closed]
            break
        if len(closes) < 2:
            return None, False
        atr: float | None = None
        if want_atr:
            atr_pct = _atr_pct(highs, lows, closes)
            atr = atr_pct * closes[-1] if atr_pct > 0 else None
        trend_broken = False
        if want_trend and len(closes) >= 20:
            ema20 = _ema(closes, 20)
            trend_broken = closes[-1] > ema20 if is_short else closes[-1] < ema20
        return atr, trend_broken

    async def manage_open_positions(self, db: Session, scope: TenantScope) -> list[dict[str, Any]]:
        """Execute confirmed MT5 management transitions with exact-ticket semantics for a specific tenant.

        Queue-mode commands remain unapplied until the broker confirms them, which
        prevents local state from claiming a stop/partial exit that is not live.
        """
        if not self.settings.can_place_live_orders:
            return []
        states = list(
            db.scalars(
                select(PositionManagementState).where(
                    PositionManagementState.stage.in_(["OPEN", "BREAK_EVEN", "PARTIAL_PROFIT"]),
                    PositionManagementState.tenant_id == scope.tenant_id
                )
            )
        )
        results: list[dict[str, Any]] = []
        for state in states:
            try:
                current_price = await self._latest_price_for_symbol(state.execution_symbol)
                # Record the observation before the plan, so the outcome label
                # knows which level was seen first even if the exit fill is at
                # the other one.
                self.position_management.observe(db, state, current_price, scope.tenant_id)
                is_short = state.initial_stop > state.entry_price
                atr, trend_broken = await self._management_context(state.execution_symbol, is_short)
                cached = getattr(self, "_last_signal_by_symbol", {}).get(state.execution_symbol, "none")
                signal_flipped = (cached == "long" and is_short) or (cached == "short" and not is_short)
                action = self.position_management.plan(
                    state, current_price, atr=atr, trend_broken=trend_broken, signal_flipped=signal_flipped
                )
                if action.action == "NONE":
                    continue
                if self.settings.effective_execution_provider != "mt5":
                    results.append(
                        {
                            "state_id": state.id,
                            "action": action.action,
                            "status": "DEFERRED",
                            "reason": "Broker-native management adapter is not available for this provider.",
                        }
                    )
                    continue

                position = await self._resolve_mt5_long_position_to_close(state.execution_symbol)
                position_ticket = int(position["ticket"])
                client_order_id = self._build_client_order_id(
                    f"management:{state.id}:{state.version}:{action.action}", "SELL"
                )
                broker_results: list[dict[str, Any]] = []
                if action.action == "AMEND_STOP":
                    broker_results.append(
                        await self.mt5_execution.amend_position_protection(
                            db,
                            state.execution_symbol,
                            position_ticket=position_ticket,
                            stop_loss=float(action.new_stop),
                            take_profit=state.take_profit,
                            client_order_id=client_order_id,
                            owner_id=scope.tenant_id,
                            management_state_id=state.id,
                            management_expected_version=state.version,
                            management_action=action.action,
                        )
                    )
                elif action.action in {"EXIT_ALL", "PARTIAL_AND_AMEND"}:
                    close_volume = min(float(position["volume"]), float(action.exit_quantity))
                    close_result = await self.mt5_execution.close_position(
                        db,
                        state.execution_symbol,
                        Decimal(str(close_volume)),
                        position_ticket=position_ticket,
                        client_order_id=client_order_id,
                        owner_id=scope.tenant_id,
                        signal_symbol=state.execution_symbol,
                        management_state_id=state.id,
                        management_expected_version=state.version,
                        management_action=action.action,
                        post_close_stop_loss=action.new_stop,
                    )
                    broker_results.append(close_result)
                    if action.action == "PARTIAL_AND_AMEND" and not close_result.get("is_queued"):
                        broker_results.append(
                            await self.mt5_execution.amend_position_protection(
                                db,
                                state.execution_symbol,
                                position_ticket=position_ticket,
                                stop_loss=float(action.new_stop),
                                take_profit=state.take_profit,
                                client_order_id=f"{client_order_id}-protect",
                                owner_id=scope.tenant_id,
                            )
                        )

                confirmed = bool(broker_results) and all(not item.get("is_queued") for item in broker_results)
                if confirmed:
                    self.position_management.apply(db, action, current_price, tenant_id=scope.tenant_id)
                    if action.action == "EXIT_ALL":
                        self.position_management.close_symbol(db, state.execution_symbol, scope.tenant_id)
                results.append(
                    {
                        "state_id": state.id,
                        "action": action.action,
                        "status": "CONFIRMED" if confirmed else "QUEUED",
                        "reason": action.reason,
                        "position_ticket": position_ticket,
                    }
                )
            except Exception as exc:
                results.append(
                    {"state_id": state.id, "action": "ERROR", "status": "FAILED", "reason": str(exc)}
                )
        return results

    async def manage_open_positions_platform(self, db: Session, scope: PlatformScope) -> list[dict[str, Any]]:
        """Diagnostic/test-only platform sweep.

        Tenant isolation is preserved by iterating tenants and reusing the
        tenant-scoped management path; this method never issues an unscoped
        position query or stamps a job with the platform owner.
        """
        from app.services.tenancy import TenantScope

        tenant_ids = list(
            db.scalars(
                select(PositionManagementState.tenant_id)
                .where(
                    PositionManagementState.stage.in_(["OPEN", "BREAK_EVEN", "PARTIAL_PROFIT"]),
                    PositionManagementState.tenant_id.is_not(None),
                )
                .distinct()
            )
        )
        results: list[dict[str, Any]] = []
        for tenant_id in tenant_ids:
            if not tenant_id:
                continue
            results.extend(
                await self.manage_open_positions(
                    db,
                    TenantScope(
                        tenant_id=str(tenant_id),
                        actor_user_id=scope.actor_user_id,
                        actor_public_id=scope.actor_public_id,
                        session_id=scope.session_id,
                        role="PLATFORM_ADMIN",
                        request_id=scope.request_id,
                    ),
                )
            )
        return results

    # --- Paper cycle: the one active user paper config (item 14 + 19) ---
    #
    # This path never places a broker order. It runs only when the service
    # cannot place live orders (dry run), so a paper cycle can never send an
    # order to a broker. New entries use only the one active user paper
    # config. A closed paper sell books its result to the paper account of
    # the config that opened the trade, even after that config was switched
    # off, so an open trade from a switched-off config still closes under
    # its own config and its own account.

    @staticmethod
    def _paper_parameters(update: dict[str, Any]) -> dict[str, Any]:
        try:
            parsed = json.loads(str(update.get("strategy_parameters_json") or "{}"))
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}

    def _paper_runtime_settings(self, update: dict[str, Any]) -> Settings:
        """A paper-copy of these settings with the active paper config applied."""
        params = self._paper_parameters(update)
        return self.settings.model_copy(
            update={
                **update,
                "dry_run": True,
                "strategy_parameters_json": json.dumps(params),
            }
        )

    def _paper_open_config_id(self, db: Session, signal_symbol: str, tenant_id: str) -> int | None:
        """The paper config that owns an open (not yet closed) paper trade."""
        rows = db.scalars(
            select(Trade)
            .where(
                func.coalesce(Trade.signal_symbol, Trade.symbol) == signal_symbol,
                Trade.status.in_(["FILLED", "SIMULATED"]),
                Trade.is_dry_run.is_(True),
                Trade.tenant_id == tenant_id,
                Trade.strategy_config_id.is_not(None),
            )
            .order_by(Trade.created_at.asc(), Trade.id.asc())
        ).all()
        seen: set[int] = set()
        config_ids: list[int] = []
        for row in rows:
            config_id = int(row.strategy_config_id)
            if config_id in seen:
                continue
            seen.add(config_id)
            config_ids.append(config_id)
        for config_id in config_ids:
            if self._paper_open_lots(db, tenant_id, config_id, signal_symbol):
                return config_id
        return None

    def _book_paper_close(
        self,
        db: Session,
        scope: TenantScope,
        *,
        sell_trade: Trade,
    ) -> dict[str, Any] | None:
        """Book one closed paper sell to its config's paper account."""
        if not sell_trade.is_dry_run or sell_trade.side != "SELL":
            return None
        config_id = sell_trade.strategy_config_id
        if config_id is None:
            return None
        ledger = PaperLedgerService()
        account = ledger.get_account_for_config(db, scope, int(config_id))
        if account is None:
            return None
        open_lots = self._paper_open_lots(
            db,
            scope.tenant_id,
            int(config_id),
            str(sell_trade.signal_symbol or sell_trade.symbol or ""),
            exclude_trade_id=int(sell_trade.id),
        )
        entry_trade = open_lots[0]["trade"] if open_lots else None
        if entry_trade is None:
            return None
        swap = paper_swap(
            entry_trade.created_at if entry_trade is not None else None,
            sell_trade.created_at,
            float(sell_trade.quote_amount or 0.0),
            self.settings,
        )
        sell_fee = float(sell_trade.fee_amount or 0.0)
        # TradeAccounting already subtracts the sell fee. The ledger posts
        # COMMISSION separately, so add the fee back for the REALIZED_PNL row.
        ledger_pnl = float(sell_trade.realized_pnl or 0.0) + sell_fee
        return ledger.record_trade_result(
            db,
            scope,
            int(account.id),
            realized_pnl=ledger_pnl,
            commission=sell_fee,
            swap=swap,
            trade_id=int(sell_trade.id),
        )

    def _paper_open_lots(
        self,
        db: Session,
        tenant_id: str,
        config_id: int,
        symbol: str,
        *,
        exclude_trade_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return open paper BUY lots after FIFO matching against paper sells."""
        rows = db.scalars(
            select(Trade)
            .where(
                Trade.tenant_id == tenant_id,
                Trade.strategy_config_id == config_id,
                Trade.is_dry_run.is_(True),
                Trade.side.in_(["BUY", "SELL"]),
                func.coalesce(Trade.signal_symbol, Trade.symbol) == symbol,
                Trade.status.in_(["FILLED", "SIMULATED"]),
            )
            .order_by(Trade.created_at.asc(), Trade.id.asc())
        ).all()
        if exclude_trade_id is not None:
            rows = [row for row in rows if int(row.id) != int(exclude_trade_id)]
        lots: list[dict[str, Any]] = []
        for row in rows:
            qty = float(row.quantity or 0.0)
            if qty <= 0.0:
                continue
            if row.side == "BUY":
                lots.append({"trade": row, "remaining": qty})
                continue
            remaining = qty
            for lot in lots:
                if lot["remaining"] <= 0.0:
                    continue
                matched = min(float(lot["remaining"]), remaining)
                lot["remaining"] -= matched
                remaining -= matched
                if remaining <= 0.0:
                    break
        return [lot for lot in lots if float(lot["remaining"]) > 1e-12]

    async def _process_paper_protective_exits(
        self,
        db: Session,
        scope: TenantScope,
        *,
        account: Any,
        active_id: int,
        symbol: str,
    ) -> dict[str, Any] | None:
        """Close an open paper lot when a candle hits its stop or target."""
        lots = self._paper_open_lots(db, scope.tenant_id, active_id, symbol)
        if not lots:
            return None
        now = datetime.now(UTC)
        interval = interval_seconds(self.settings.effective_strategy_candle_interval)

        def _age_seconds(lot: dict[str, Any]) -> float:
            created = getattr(lot["trade"], "created_at", None)
            if created is None:
                return float(interval)
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            return (now - created).total_seconds()

        if not any(_age_seconds(lot) >= interval for lot in lots):
            return None
        try:
            candles = await self.get_market_candles(
                symbol,
                self.settings.effective_strategy_candle_interval,
                limit=200,
                provider_aware=True,
            )
        except Exception:
            return None
        if not candles:
            return None
        for lot in lots:
            entry_trade = lot["trade"]
            exit_info = check_protective_exit(entry_trade, candles, entry_time=entry_trade.created_at)
            if exit_info is None:
                continue
            qty = float(lot["remaining"])
            fill_price = float(exit_info["price"])
            quote_amount = fill_price * qty
            fee = quote_amount * float(self.settings.fee_rate)
            buy_qty = float(entry_trade.quantity or 0.0) or 1.0
            unit_cost = (
                float(entry_trade.quote_amount or 0.0) + float(entry_trade.fee_amount or 0.0)
            ) / buy_qty
            realized_pnl = (fill_price - unit_cost) * qty - fee
            cost_basis = unit_cost * qty
            realized_pct = (realized_pnl / cost_basis * 100.0) if cost_basis else None
            trade_symbol = str(entry_trade.signal_symbol or entry_trade.symbol or symbol)
            sell_trade = Trade(
                tenant_id=scope.tenant_id,
                symbol=entry_trade.symbol or trade_symbol,
                signal_symbol=trade_symbol,
                execution_symbol=entry_trade.execution_symbol or trade_symbol,
                side="SELL",
                quantity=qty,
                price=fill_price,
                quote_amount=quote_amount,
                rsi_value=float(entry_trade.rsi_value or 0.0),
                signal="SELL",
                status="SIMULATED",
                is_dry_run=True,
                strategy_config_id=active_id,
                intended_price=fill_price,
                fill_price=fill_price,
                slippage_pct=0.0,
                fee_amount=fee,
                entry_stop_loss=entry_trade.entry_stop_loss,
                entry_take_profit=entry_trade.entry_take_profit,
                strategy_weights=entry_trade.strategy_weights,
                realized_pnl=realized_pnl,
                realized_pnl_pct=realized_pct,
                outcome=self._resolve_trade_outcome_label(realized_pnl),
                reconciliation_status="SKIPPED",
                notes=f"Paper {exit_info['reason']} exit" + (" (gap open)" if exit_info.get("gap") else ""),
            )
            db.add(sell_trade)
            db.commit()
            db.refresh(sell_trade)
            booked = self._book_paper_close(db, scope, sell_trade=sell_trade)
            return {
                "paper": True,
                "active": True,
                "action": "SELL",
                "strategy_config_id": active_id,
                "strategy_config_track": "user_paper",
                "trade": trade_to_dict(sell_trade),
                "paper_account": (booked or {}).get("account") or PaperLedgerService.serialize_account(account),
                "paper_entries": (booked or {}).get("entries") or [],
                "exit_reason": exit_info["reason"],
                "gap_open": bool(exit_info.get("gap")),
                "disclaimer": PAPER_DISCLAIMER,
            }
        return None

    async def run_paper_cycle_for_symbol(
        self,
        db: Session,
        symbol: str,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        """Run one paper cycle for one symbol under the one active paper config.

        Returns ``active: False`` and makes no trade when there is no active
        user paper config, when this service can place live orders, or when
        the active paper config has no paper account yet.
        """
        tenant_id = scope.tenant_id if scope is not None else "local"
        effective_scope = scope if scope is not None else TenantScope(tenant_id=tenant_id)
        # Paper mode is plan-driven: the paper-only service copy below forces
        # dry_run=True, so it is safe even when this service can place live
        # orders for a paid tenant.
        update = paper_runtime_update(db, tenant_id)
        if update is None:
            return {
                "paper": True,
                "active": False,
                "message": "No active user paper strategy.",
                "strategy_config_id": None,
                "strategy_config_track": "",
                "trade": None,
                "paper_account": None,
                "disclaimer": PAPER_DISCLAIMER,
            }
        active_id = int(update["strategy_config_id"])
        ledger = PaperLedgerService()
        account = ledger.get_account_for_config(db, effective_scope, active_id)
        if account is None:
            return {
                "paper": True,
                "active": False,
                "message": "The active paper strategy has no paper account yet.",
                "strategy_config_id": active_id,
                "strategy_config_track": "user_paper",
                "trade": None,
                "paper_account": None,
                "disclaimer": PAPER_DISCLAIMER,
            }

        protected = await self._process_paper_protective_exits(
            db,
            effective_scope,
            account=account,
            active_id=active_id,
            symbol=symbol,
        )
        if protected is not None:
            return protected

        paper_settings = self._paper_runtime_settings(update)
        paper_service = TradingService(
            paper_settings,
            binance_client=self.binance,
            market_data_client=self._market_data_client,
            mt5_client=self.mt5,
        )
        # A user paper config holds exactly one strategy. The live
        # engine needs two agreeing strategies, so it would never
        # trade for a one-strategy paper config. PaperStrategyEngine
        # lowers the count to one for paper only. It is dry-run only
        # and can never place a real order.
        paper_service.strategy_engine = PaperStrategyEngine(
            paper_settings,
            strategy_parameters=self._paper_parameters(update),
        )
        snapshot = await paper_service.build_snapshot_for_symbol(db, symbol)
        result = self._build_cycle_result(snapshot)
        result.update(
            {
                "paper": True,
                "active": True,
                "strategy_config_id": active_id,
                "strategy_config_track": "user_paper",
                "paper_account": PaperLedgerService.serialize_account(account),
                "disclaimer": PAPER_DISCLAIMER,
            }
        )

        if snapshot.suggested_action not in {"BUY", "SELL"}:
            return result

        # A sell closes the open paper trade of the config that opened it.
        # That config may already be switched off; it still closes under its
        # own config and books to its own paper account. The sell trade is
        # tagged with the active config by the paper settings, so retag it
        # to the owning config before it is saved.
        if snapshot.suggested_action == "SELL":
            open_config_id = self._paper_open_config_id(db, snapshot.signal_symbol, tenant_id)
            if open_config_id is None:
                result["execution_block"] = "No open paper trade to close."
                return result
            if int(open_config_id) != active_id:
                snapshot = replace(snapshot, strategy_config_id=int(open_config_id))

        async with paper_service._get_symbol_lock(snapshot.execution_symbol):
            try:
                if snapshot.suggested_action == "BUY":
                    trade = await paper_service._execute_buy(
                        db, snapshot, request_id=request_id, scope=effective_scope
                    )
                else:
                    trade = await paper_service._execute_sell(
                        db, snapshot, request_id=request_id, scope=effective_scope
                    )
            except ExecutionBlockedError as exc:
                result["execution_block"] = str(exc)
                return result
            except PaperLedgerError as exc:
                result["execution_block"] = str(exc)
                return result

        result["trade"] = trade_to_dict(trade)

        if trade.side == "BUY":
            if trade.strategy_config_id != active_id:
                result["execution_block"] = "Paper buy belongs to another strategy config."
            return result

        booked = self._book_paper_close(db, effective_scope, sell_trade=trade)
        if booked is not None:
            result["paper_account"] = booked["account"]
            result["paper_entries"] = booked["entries"]
        return result

    async def run_paper_cycle(
        self,
        db: Session,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        """Run one paper cycle for the configured symbol under the active paper config."""
        symbol = self.settings.effective_market_data_symbol
        return await self.run_paper_cycle_for_symbol(
            db, symbol, request_id=request_id, scope=scope
        )

    async def _maybe_retrain_ml_model(self, db: Session) -> None:
        if not (self.settings.ml_enabled and self.settings.ml_auto_retrain_enabled):
            return
        now_ts = time.time()
        interval = max(60, int(self.settings.ml_retrain_interval_seconds))
        if self._ml_last_retrain_ts is not None and (now_ts - self._ml_last_retrain_ts) < interval:
            return
        self.train_ml_model(db)
        self._ml_last_retrain_ts = now_ts

    async def run_cycle(
        self,
        db: Session,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> dict[str, Any]:
        snapshot = await self.build_snapshot(db)
        result = self._build_cycle_result(snapshot)

        if snapshot.suggested_action in {"BUY", "SELL"}:
            async with self._get_symbol_lock(snapshot.execution_symbol):
                block_reason = await self._execution_block_reason(db, snapshot, request_id=request_id, scope=scope)
                if block_reason:
                    result["execution_block"] = block_reason
                    return result

                try:
                    if snapshot.suggested_action == "BUY":
                        trade = await self._execute_buy(db, snapshot, request_id=request_id, scope=scope)
                        result["trade"] = trade_to_dict(trade)
                    elif snapshot.suggested_action == "SELL":
                        trade = await self._execute_sell(db, snapshot, request_id=request_id, scope=scope)
                        result["trade"] = trade_to_dict(trade)
                except ExecutionBlockedError as exc:
                    result["execution_block"] = str(exc)

        return result

    async def run_backtest(
        self,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        market_data_symbol: str | None = None,
        db: Session | None = None,
        tenant_id: str | None = None,
        use_signal_engine: bool = False,
        input_series: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if history_limit <= max(self.settings.rsi_period, 60):
            raise ValueError("history_limit must be greater than 60 candles.")
        if initial_balance <= 0:
            raise ValueError("initial_balance must be greater than zero.")

        per_trade_amount = float(trade_amount if trade_amount is not None else self.settings.trade_amount_usdt)
        if per_trade_amount <= 0:
            raise ValueError("trade_amount must be greater than zero.")

        effective_fee_rate = float(fee_rate if fee_rate is not None else self.settings.fee_rate)
        if effective_fee_rate < 0:
            raise ValueError("fee_rate must be zero or greater.")

        symbol_override = market_data_symbol.strip() if market_data_symbol else None
        signal_symbol = self._get_signal_symbol(symbol_override)
        execution_symbol = self._get_execution_symbol(symbol_override)

        series: dict[str, list[float]] | None = None
        selected_provider = self.settings.effective_market_data_provider
        market_data_symbol = self.settings.effective_market_data_symbol
        selected_client: Any | None = None
        errors: list[str] = []

        if input_series is not None:
            series = input_series
            selected_provider = "recorded"
            market_data_symbol = market_data_symbol or self.settings.trading_symbol
        else:
            timeout_seconds = max(1.0, float(getattr(self.settings, "market_data_total_timeout_seconds", 15.0) or 15.0))

            async def _fetch_market_series() -> tuple[dict[str, list[float]], str, str, Any] | None:
                for provider, candidate_symbol, client in self._market_data_candidates(symbol_override=symbol_override):
                    try:
                        klines = await client.get_klines(
                            symbol=candidate_symbol,
                            interval=self.settings.effective_strategy_candle_interval,
                            limit=history_limit,
                        )
                        return self._extract_series(klines), provider, candidate_symbol, client
                    except Exception as exc:
                        detail = str(exc).strip() or exc.__class__.__name__
                        errors.append(f"{provider}: {detail}")
                return None

            try:
                fetched = await asyncio.wait_for(_fetch_market_series(), timeout=timeout_seconds)
            except asyncio.TimeoutError:
                errors.append(f"Market data did not answer within {timeout_seconds:g} seconds.")
                fetched = None
            if fetched is not None:
                series, selected_provider, market_data_symbol, selected_client = fetched

        if series is None:
            raise RuntimeError(" | ".join(errors) or "No market data providers succeeded.")

        if selected_client is None and input_series is None:
            raise RuntimeError("No market data client selected for backtest run.")

        if selected_client is None:
            from app.services.binance import SymbolRules

            rules = SymbolRules(
                symbol=execution_symbol,
                base_asset="BASE",
                quote_asset="QUOTE",
                step_size=__import__("decimal").Decimal("0.000001"),
                min_qty=__import__("decimal").Decimal("0.00001"),
                min_notional=__import__("decimal").Decimal("1"),
            )
        else:
            rules = await self._get_sizing_rules(
                selected_provider,
                market_data_symbol,
                selected_client,
                execution_symbol_override=symbol_override,
            )

        # Closed candles only (matches the engine rule): drop the
        # still-forming last row MT5/Binance returns, so backtests
        # only trade on completed candles too.
        closes = list(series["closes"])[:-1]
        highs = list(series["highs"])[:-1]
        lows = list(series["lows"])[:-1]
        volumes = list(series["volumes"])[:-1]

        warmup = max(60, self.settings.rsi_period + 1)
        usable = len(closes) - warmup
        if usable < 60:
            raise ValueError("Not enough candles after warmup to create train/validation/oos windows.")

        train_pct = min(max(float(self.settings.backtest_train_pct), 10.0), 80.0)
        validation_pct = min(max(float(self.settings.backtest_validation_pct), 5.0), 40.0)
        train_end = warmup + int(usable * (train_pct / 100.0))
        validation_end = train_end + int(usable * (validation_pct / 100.0))
        train_end = min(max(train_end, warmup + 10), len(closes) - 20)
        validation_end = min(max(validation_end, train_end + 10), len(closes) - 5)

        spread_bps = max(0.0, float(self.settings.backtest_spread_bps))
        slippage_bps = max(0.0, float(self.settings.backtest_slippage_bps))
        cost_profile = None
        if db is not None:
            cost_profile = ExecutionCostService.resolve(
                db,
                scope=TenantScope(tenant_id=tenant_id) if tenant_id else None,
                provider=selected_provider,
                execution_symbol=execution_symbol,
                minimum_samples=self.settings.backtest_empirical_cost_min_samples,
            )
        if cost_profile is not None:
            spread_bps = float(cost_profile.median_spread_bps)
            slippage_bps = float(cost_profile.median_slippage_bps)
            if fee_rate is None:
                effective_fee_rate = float(cost_profile.median_fee_bps) / 10000.0
        latency_bars = max(0, int(self.settings.backtest_latency_bars))
        partial_fill_min = min(max(float(self.settings.backtest_partial_fill_min_pct) / 100.0, 0.1), 1.0)
        min_notional = float(rules.min_notional)

        random_seed = int(self.settings.backtest_random_seed)

        def simulate_window(
            start: int,
            end: int,
            start_equity: float,
            confidence_threshold: float,
        ) -> dict[str, Any]:
            rng = random.Random(random_seed + (start * 1009) + (end * 9176))
            cash_balance = start_equity
            open_quantity = 0.0
            entry_cost = 0.0
            stop_loss = 0.0
            take_profit = 0.0
            completed_trades = 0
            winning_trades = 0
            buy_signals = 0
            sell_signals = 0
            cumulative_confidence = 0.0
            signal_count = 0
            peak_equity = start_equity
            max_drawdown_pct = 0.0
            order_events = 0
            partial_fill_events = 0
            trade_returns: list[float] = []
            equity_curve: list[dict[str, float | int]] = []
            trades: list[dict[str, Any]] = []
            entry_timestamp: int | None = None
            entry_price: float = 0.0

            for index in range(start, end):
                price = closes[index]
                timestamp = int(series.get("timestamps", [index] * len(closes))[index])
                window_series = {
                    "closes": closes[: index + 1],
                    "highs": highs[: index + 1],
                    "lows": lows[: index + 1],
                    "volumes": volumes[: index + 1],
                }
                _eval_kwargs = {}
                if self._engine_accepts_kwarg("symbol"):
                    _eval_kwargs["symbol"] = self.settings.trading_symbol
                decision = self.strategy_engine.evaluate(window_series, self.settings.effective_strategy_candle_interval, **_eval_kwargs)
                signal_dir = "none"
                if use_signal_engine:
                    try:
                        candles = signal_candles_from_series(window_series)
                        if candles is not None:
                            signal_dir = str(self.signal_engine.evaluate(candles, symbol=self.settings.trading_symbol).direction)
                    except Exception:
                        signal_dir = "none"
                cumulative_confidence += decision.confidence
                signal_count += 1
                policy_result = DecisionPolicy.evaluate(
                    DecisionPolicyInput(
                        action=decision.action,
                        confidence=decision.confidence,
                        minimum_confidence=confidence_threshold,
                        position_quantity=open_quantity,
                    )
                )
                effective_action = policy_result.action

                latency_index = min(end - 1, index + latency_bars)
                market_reference = closes[latency_index]

                if open_quantity > 0:
                    exit_signal = effective_action == "SELL"
                    if use_signal_engine and signal_dir in {"long", "short"}:
                        # Flip-exit only when profitable.
                        unrealized = price * open_quantity - entry_cost
                        if unrealized > 0 and ((signal_dir == "short") ):
                            exit_signal = True
                    hit_sl = bool(stop_loss and lows[index] <= stop_loss)
                    hit_tp = bool(take_profit and highs[index] >= take_profit)
                    if hit_sl or hit_tp or exit_signal:
                        sell_signals += 1
                        order_events += 1
                        slip_bps = rng.uniform(0.0, slippage_bps)
                        # Protective exits use a deterministic, conservative
                        # same-bar policy: stop wins when SL and TP both touch.
                        exit_reference = stop_loss if hit_sl else take_profit if hit_tp else market_reference
                        fill_price = exit_reference * (1.0 - (spread_bps / 20000.0) - (slip_bps / 10000.0))
                        fill_quantity = open_quantity
                        fill_notional = fill_quantity * fill_price
                        if fill_notional >= min_notional and fill_quantity > 0:
                            cost_basis = (entry_cost / open_quantity) if open_quantity > 0 else 0.0
                            realized_cost = cost_basis * fill_quantity
                            sell_fee = fill_notional * effective_fee_rate
                            net_value = fill_notional - sell_fee
                            cash_balance += net_value
                            open_quantity = max(0.0, open_quantity - fill_quantity)
                            entry_cost = max(0.0, entry_cost - realized_cost)
                            completed_trades += 1
                            pnl = net_value - realized_cost
                            if pnl > 0:
                                winning_trades += 1
                            if realized_cost > 0:
                                trade_returns.append(pnl / realized_cost)
                            trades.append(
                                {
                                    "entry_time": entry_timestamp,
                                    "exit_time": timestamp,
                                    "side": "long",
                                    "entry_price": round(entry_price, 8),
                                    "exit_price": round(fill_price, 8),
                                    "quantity": round(fill_quantity, 8),
                                    "realized_pnl": round(pnl, 8),
                                    "reason": "stop_loss" if hit_sl else "take_profit" if hit_tp else "signal_exit",
                                    "win": bool(pnl > 0),
                                }
                            )
                            if open_quantity <= 0:
                                stop_loss = 0.0
                                take_profit = 0.0

                # A new entry may only start the candle AFTER the fill
                # candle, never on the fill candle itself: the fill
                # price already uses market_reference at latency_index,
                # so the position must not see that candle's SL/TP.
                filled_this_bar = (
                    open_quantity > 0
                    and index <= latency_index
                )
                entry_allowed = (not use_signal_engine) or signal_dir in {"long", "none"}
                if not filled_this_bar and open_quantity <= 0 and effective_action == "BUY" and cash_balance > 0 and entry_allowed:
                    buy_signals += 1
                    order_events += 1
                    allocation = min(per_trade_amount, cash_balance)
                    if allocation >= min_notional:
                        slip_bps = rng.uniform(0.0, slippage_bps)
                        fill_ratio = rng.uniform(partial_fill_min, 1.0)
                        if fill_ratio < 0.999:
                            partial_fill_events += 1
                        fill_price = market_reference * (1.0 + (spread_bps / 20000.0) + (slip_bps / 10000.0))
                        raw_quantity = (allocation / fill_price) if fill_price > 0 else 0.0
                        fill_quantity = raw_quantity * fill_ratio
                        fill_notional = fill_quantity * fill_price
                        if fill_notional >= min_notional and fill_quantity > 0:
                            buy_fee = fill_notional * effective_fee_rate
                            total_spend = fill_notional + buy_fee
                            if total_spend <= cash_balance:
                                cash_balance -= total_spend
                                open_quantity = fill_quantity
                                entry_cost = total_spend
                                entry_timestamp = timestamp
                                entry_price = fill_price
                                stop_loss = float(decision.stop_loss or (price * 0.995))
                                take_profit = float(decision.take_profit or (price * 1.01))

                current_equity = cash_balance + (open_quantity * price)
                peak_equity = max(peak_equity, current_equity)
                if peak_equity > 0:
                    drawdown_pct = ((peak_equity - current_equity) / peak_equity) * 100
                    max_drawdown_pct = max(max_drawdown_pct, drawdown_pct)
                equity_curve.append({"timestamp": timestamp, "equity": round(current_equity, 8)})

            latest_price = closes[end - 1]
            ending_equity = cash_balance + (open_quantity * latest_price)
            net_pnl = ending_equity - start_equity
            roi_pct = (net_pnl / start_equity) * 100 if start_equity > 0 else 0.0
            win_rate_pct = (winning_trades / completed_trades * 100) if completed_trades else 0.0
            avg_confidence = (cumulative_confidence / signal_count) if signal_count else 0.0
            partial_fill_rate = (partial_fill_events / order_events * 100) if order_events else 0.0
            return {
                "start": start,
                "end": end,
                "candles": max(0, end - start),
                "starting_equity": round(start_equity, 2),
                "ending_equity": round(ending_equity, 2),
                "net_pnl": round(net_pnl, 2),
                "roi_pct": round(roi_pct, 2),
                "completed_trades": completed_trades,
                "winning_trades": winning_trades,
                "win_rate_pct": round(win_rate_pct, 2),
                "buy_signals": buy_signals,
                "sell_signals": sell_signals,
                "avg_confidence": round(avg_confidence, 4),
                "max_drawdown_pct": round(max_drawdown_pct, 2),
                "open_position_quantity": round(open_quantity, 8),
                "partial_fill_rate_pct": round(partial_fill_rate, 2),
                "trade_returns": trade_returns,
                "equity_curve": equity_curve,
                "trades": trades,
            }

        confidence_candidates = sorted(
            set([0.50, 0.55, 0.60, 0.65, 0.70, self.settings.effective_strategy_min_confidence_threshold])
        )
        train_candidates = [
            simulate_window(warmup, train_end, initial_balance, threshold) for threshold in confidence_candidates
        ]
        selected_index = max(
            range(len(train_candidates)),
            key=lambda index: float(train_candidates[index]["roi_pct"])
            - (0.25 * float(train_candidates[index]["max_drawdown_pct"])),
        )
        selected_confidence = confidence_candidates[selected_index]
        train_metrics = train_candidates[selected_index]
        validation_metrics = simulate_window(train_end, validation_end, initial_balance, selected_confidence)
        oos_metrics = simulate_window(validation_end, len(closes), initial_balance, selected_confidence)

        walk_forward_steps = max(1, int(self.settings.backtest_walk_forward_steps))
        step_span = max(10, (len(closes) - warmup) // (walk_forward_steps + 1))
        walk_forward_runs: list[dict[str, Any]] = []
        for step in range(walk_forward_steps):
            test_start = warmup + step_span + (step * step_span)
            test_end = min(len(closes), test_start + step_span)
            if test_end - test_start < 10:
                continue
            wf_train_end = test_start
            wf_train_start = max(warmup, wf_train_end - (step_span * 2))
            wf_candidates = [
                simulate_window(wf_train_start, wf_train_end, initial_balance, threshold)
                for threshold in confidence_candidates
            ]
            wf_selected_index = max(
                range(len(wf_candidates)),
                key=lambda index: float(wf_candidates[index]["roi_pct"])
                - (0.25 * float(wf_candidates[index]["max_drawdown_pct"])),
            )
            wf_threshold = confidence_candidates[wf_selected_index]
            wf_metrics = simulate_window(test_start, test_end, initial_balance, wf_threshold)
            walk_forward_runs.append(
                {
                    "step": step + 1,
                    "test_start": test_start,
                    "test_end": test_end,
                    "selected_confidence_threshold": wf_threshold,
                    "roi_pct": wf_metrics["roi_pct"],
                    "win_rate_pct": wf_metrics["win_rate_pct"],
                    "max_drawdown_pct": wf_metrics["max_drawdown_pct"],
                }
            )

        monte_carlo_paths = max(10, int(self.settings.backtest_monte_carlo_paths))
        source_returns = list(oos_metrics["trade_returns"])
        monte_carlo: dict[str, Any]
        if source_returns:
            simulated_rois: list[float] = []
            sample_size = len(source_returns)
            monte_carlo_rng = random.Random(random_seed + 880301)
            for _ in range(monte_carlo_paths):
                equity = initial_balance
                for _ in range(sample_size):
                    sampled_return = monte_carlo_rng.choice(source_returns)
                    equity *= (1.0 + sampled_return)
                simulated_rois.append(((equity - initial_balance) / initial_balance) * 100.0)
            sorted_rois = sorted(simulated_rois)
            p5 = sorted_rois[max(0, int(0.05 * (len(sorted_rois) - 1)))]
            p50 = sorted_rois[max(0, int(0.50 * (len(sorted_rois) - 1)))]
            p95 = sorted_rois[max(0, int(0.95 * (len(sorted_rois) - 1)))]
            monte_carlo = {
                "paths": monte_carlo_paths,
                "p5_roi_pct": round(p5, 2),
                "p50_roi_pct": round(p50, 2),
                "p95_roi_pct": round(p95, 2),
            }
        else:
            monte_carlo = {
                "paths": monte_carlo_paths,
                "status": "insufficient-trade-returns",
            }

        wf_avg_roi = 0.0
        if walk_forward_runs:
            wf_avg_roi = sum(float(item.get("roi_pct") or 0.0) for item in walk_forward_runs) / len(walk_forward_runs)
        mc_p5 = float(monte_carlo.get("p5_roi_pct", -9999.0)) if isinstance(monte_carlo, dict) else -9999.0
        trust_gate_passed = bool(
            oos_metrics["roi_pct"] > 0
            and oos_metrics["max_drawdown_pct"] <= max(train_metrics["max_drawdown_pct"] * 1.5, 10.0)
            and wf_avg_roi > 0
            and (mc_p5 > -15.0 or monte_carlo.get("status") == "insufficient-trade-returns")
        )

        latest_price = closes[-1]
        latest_rsi = calculate_rsi(closes, self.settings.rsi_period)
        bootstrap: dict[str, Any]
        if source_returns:
            bootstrap_rng = random.Random(random_seed + 99173)
            bootstrap_means = sorted(
                mean([bootstrap_rng.choice(source_returns) for _ in source_returns])
                for _ in range(500)
            )
            bootstrap = {
                "samples": 500,
                "mean_return_p5": round(bootstrap_means[24], 8),
                "mean_return_p50": round(bootstrap_means[249], 8),
                "mean_return_p95": round(bootstrap_means[474], 8),
            }
        else:
            bootstrap = {"samples": 0, "status": "insufficient-trade-returns"}
        parameter_sensitivity = [
            {
                "confidence_threshold": threshold,
                "roi_pct": metrics["roi_pct"],
                "max_drawdown_pct": metrics["max_drawdown_pct"],
                "completed_trades": metrics["completed_trades"],
            }
            for threshold, metrics in zip(confidence_candidates, train_candidates)
        ]

        return {
            "symbol": signal_symbol,
            "signal_symbol": signal_symbol,
            "execution_symbol": execution_symbol,
            "market_data_symbol": market_data_symbol,
            "market_data_provider": selected_provider,
            "interval": self.settings.effective_strategy_candle_interval,
            "candles": len(closes),
            "strategy_mode": "adaptive-combined-10",
            "simulation_mode": "event-driven-simulator",
            "random_seed": random_seed,
            "selected_confidence_threshold": selected_confidence,
            "initial_balance": round(initial_balance, 2),
            "trade_amount": round(per_trade_amount, 2),
            "fee_rate": effective_fee_rate,
            "latest_price": latest_price,
            "latest_rsi": latest_rsi,
            "open_position_quantity": oos_metrics["open_position_quantity"],
            "completed_trades": oos_metrics["completed_trades"],
            "winning_trades": oos_metrics["winning_trades"],
            "win_rate_pct": oos_metrics["win_rate_pct"],
            "buy_signals": oos_metrics["buy_signals"],
            "sell_signals": oos_metrics["sell_signals"],
            "avg_confidence": oos_metrics["avg_confidence"],
            "ending_equity": oos_metrics["ending_equity"],
            "net_pnl": oos_metrics["net_pnl"],
            "roi_pct": oos_metrics["roi_pct"],
            "max_drawdown_pct": oos_metrics["max_drawdown_pct"],
            "oos_equity_curve": oos_metrics["equity_curve"],
            "oos_trade_returns": oos_metrics["trade_returns"],
            "oos_trades": oos_metrics["trades"],
            "windows": {
                "train": {k: v for k, v in train_metrics.items() if k not in {"trade_returns", "trades"}},
                "validation": {k: v for k, v in validation_metrics.items() if k not in {"trade_returns", "trades"}},
                "out_of_sample": {k: v for k, v in oos_metrics.items() if k not in {"trade_returns", "trades"}},
            },
            "walk_forward": {
                "steps": len(walk_forward_runs),
                "runs": walk_forward_runs,
            },
            "monte_carlo": monte_carlo,
            "bootstrap": bootstrap,
            "parameter_sensitivity": parameter_sensitivity,
            "estimated_transaction_costs": round(
                sum(abs(value) for value in oos_metrics["trade_returns"]) * effective_fee_rate,
                8,
            ),
            "trust_assessment": {
                "parameter_set_trusted": trust_gate_passed,
                "oos_roi_pct": oos_metrics["roi_pct"],
                "walk_forward_avg_roi_pct": round(wf_avg_roi, 2),
                "monte_carlo_p5_roi_pct": round(mc_p5, 2) if mc_p5 > -9000 else None,
            },
            "simulation_assumptions": {
                "cost_source": "empirical_profile" if cost_profile is not None else "configured_fallback",
                "cost_profile_sample_size": cost_profile.sample_size if cost_profile is not None else 0,
                "cost_profile_session": cost_profile.session_label if cost_profile is not None else None,
                "spread_bps": spread_bps,
                "slippage_bps": slippage_bps,
                "latency_bars": latency_bars,
                "partial_fill_min_pct": round(partial_fill_min * 100.0, 2),
                "minimum_notional": min_notional,
                "same_bar_exit_policy": "stop-first-conservative",
                "window_equity_policy": "independent-fixed-initial-equity",
            },
        }

    async def run_portfolio_backtest(
        self,
        symbols: list[str],
        *,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        db: Session | None = None,
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        normalized = list(dict.fromkeys(str(symbol).strip() for symbol in symbols if str(symbol).strip()))
        if len(normalized) < 2:
            raise ValueError("Portfolio backtesting requires at least two distinct symbols.")

        per_symbol = [
            await self.run_backtest(
                history_limit=history_limit,
                initial_balance=initial_balance,
                market_data_symbol=symbol,
                db=db,
                tenant_id=tenant_id,
            )
            for symbol in normalized
        ]
        curve_maps = {
            item["market_data_symbol"]: {
                int(point["timestamp"]): float(point["equity"])
                for point in item.get("oos_equity_curve", [])
            }
            for item in per_symbol
        }
        common_timestamps = sorted(set.intersection(*(set(curve) for curve in curve_maps.values())))
        if len(common_timestamps) < 2:
            raise ValueError("Symbols do not have enough synchronized out-of-sample timestamps.")

        symbol_returns: dict[str, list[float]] = {}
        for symbol, curve in curve_maps.items():
            equities = [curve[timestamp] for timestamp in common_timestamps]
            symbol_returns[symbol] = [
                (current / previous) - 1.0
                for previous, current in zip(equities[:-1], equities[1:])
                if previous > 0
            ]
        aligned_length = min(len(values) for values in symbol_returns.values())
        portfolio_returns = [
            sum(values[index] for values in symbol_returns.values()) / len(symbol_returns)
            for index in range(aligned_length)
        ]
        metrics = calculate_performance(portfolio_returns, periods_per_year=252)
        correlation: dict[str, dict[str, float]] = {}
        for left, left_returns in symbol_returns.items():
            correlation[left] = {}
            for right, right_returns in symbol_returns.items():
                value = self._pearson_corr(left_returns, right_returns)
                correlation[left][right] = round(float(value if value is not None else 0.0), 6)

        return {
            "symbols": normalized,
            "allocation": "equal-weight",
            "synchronized_observations": aligned_length,
            "common_start_timestamp": common_timestamps[0],
            "common_end_timestamp": common_timestamps[-1],
            "portfolio_metrics": metrics.to_dict(),
            "correlation_matrix": correlation,
            "per_symbol": per_symbol,
            "cost_model": {
                "fee_rate": float(self.settings.fee_rate),
                "spread_bps": float(self.settings.backtest_spread_bps),
                "slippage_bps": float(self.settings.backtest_slippage_bps),
            },
        }

    async def _execute_buy(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> Trade:
        if scope is None:
            scope = TenantScope(tenant_id="local")
        tenant_id = scope.tenant_id
        set_database_tenant(db, tenant_id)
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

        idempotency_key = self._build_idempotency_key(snapshot, "BUY", request_id=request_id, tenant_id=tenant_id)
        client_order_id = self._build_client_order_id(idempotency_key, "BUY")
        account_scope = self._current_execution_account_scope()
        execution_request = self._register_execution_request(
            db,
            snapshot,
            action="BUY",
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
            tenant_id=tenant_id,
        )
        equity_before = await self._estimate_equity(snapshot)

        live_order_placed = False
        try:
            if self.settings.can_place_live_orders:
                live_order_placed = True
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
                            f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
                        )
                    else:
                        status = "FILLED"
                        exchange_order_id = str(order.get("order") or order.get("deal"))
                        notes = (
                            f"Live MT5 market buy on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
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
                        f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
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
                if str(getattr(self.settings, "strategy_config_track", "") or "") == "user_paper":
                    average_price = paper_fill_price(snapshot.latest_price, "BUY", self.settings).price
                else:
                    average_price = snapshot.latest_price
                cummulative_quote_qty = average_price * executed_quantity
                status = "SIMULATED"
                exchange_order_id = None
                notes = (
                    f"Dry run market buy using {snapshot.market_data_provider} market data on {snapshot.execution_symbol} | "
                    f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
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
                slippage_pct=self._slippage_pct(snapshot.latest_price, average_price),
                fee_amount=float(cummulative_quote_qty) * float(self.settings.fee_rate),
                entry_stop_loss=snapshot.stop_loss,
                entry_take_profit=snapshot.take_profit,
                strategy_weights=self._strategy_weights_json(snapshot),
                strategy_config_id=getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None),
                signal_engine_direction=snapshot.signal_engine_direction,
                signal_engine_confidence=snapshot.signal_engine_confidence,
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
            _config_id = getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None)
            db.add(
                SignalJournal(
                    tenant_id=tenant_id,
                    trade_id=trade.id,
                    symbol=snapshot.signal_symbol,
                    signal="BUY",
                    direction=snapshot.signal_engine_direction,
                    confidence=snapshot.signal_engine_confidence,
                    candle_snapshot=self._candle_snapshot_json(snapshot),
                    news_context=self._news_context_json(snapshot),
                    strategy_config_id=_config_id,
                    strategy_config_version=self._strategy_config_version(db, _config_id),
                    model_version=Path(self.settings.signal_model_path).name,
                    signal_engine_key=getattr(self.settings, "signal_engine_key", None),
                    strategy_execution_mode=getattr(self.settings, "strategy_execution_mode", None),
                    outcome=trade.outcome,
                )
            )
            db.commit()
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
            self.position_management.register_entry(
                db,
                trade,
                **_setup_time_stop_policy(
                    list(getattr(snapshot, "strategy_names", []) or []),
                    self.settings.effective_strategy_candle_interval,
                ),
            )
            self._complete_execution_request(
                db,
                execution_request,
                status=status,
                broker_order_id=exchange_order_id,
            )
            await self._record_execution_cost_observation(db, snapshot, trade)
            # Charge credits only after the trade succeeded. A failure here must
            # not roll back the already completed trade.
            try:
                signal_credit = cost_for("signal_process")
                if bucket_row(db, scope, signal_credit.bucket) is not None:
                    consume_credits(db, scope, signal_credit.bucket, signal_credit.cost, "signal_process")
                if live_order_placed:
                    live_credit = cost_for("live_order_submit")
                    if bucket_row(db, scope, live_credit.bucket) is not None:
                        consume_credits(db, scope, live_credit.bucket, live_credit.cost, "live_order_submit")
            except Exception:
                pass
            return trade
        except Exception as exc:
            db.rollback()
            self._complete_execution_request(db, execution_request, status="FAILED", error=str(exc))
            raise

    async def _resolve_buy_quote_amount(self, snapshot: MarketSnapshot, rules: SymbolRules) -> Decimal:
        configured_quote = Decimal(str(self.settings.trade_amount_usdt))
        if configured_quote <= 0:
            raise ValueError("Configured trade amount must be greater than zero.")

        if not (self.settings.can_place_live_orders and self.settings.effective_execution_provider == "binance"):
            return configured_quote

        account = await self.binance.get_account_info()
        free_quote = self._extract_free_balance(account, rules.quote_asset)
        capped_quote = configured_quote

        max_exposure_pct = float(self.settings.risk_max_quote_exposure_pct)
        if max_exposure_pct > 0 and free_quote > 0:
            exposure_cap = free_quote * Decimal(str(max_exposure_pct)) / Decimal("100")
            capped_quote = min(capped_quote, exposure_cap)

        max_loss_pct = float(self.settings.risk_max_loss_per_trade_pct)
        if (
            max_loss_pct > 0
            and free_quote > 0
            and snapshot.stop_loss is not None
            and snapshot.stop_loss < snapshot.latest_price
        ):
            entry_price = Decimal(str(snapshot.latest_price))
            stop_loss = Decimal(str(snapshot.stop_loss))
            per_unit_loss = entry_price - stop_loss
            risk_budget = free_quote * Decimal(str(max_loss_pct)) / Decimal("100")
            if per_unit_loss > 0 and risk_budget > 0:
                max_quantity = risk_budget / per_unit_loss
                max_quote_from_loss = max_quantity * entry_price
                capped_quote = min(capped_quote, max_quote_from_loss)

        vol_target_pct = float(self.settings.risk_volatility_target_pct)
        vol_lookback = int(self.settings.risk_vol_lookback_candles)
        if vol_target_pct > 0 and free_quote > 0:
            try:
                klines = await self.binance.get_klines(
                    symbol=snapshot.market_data_symbol,
                    interval=self.settings.effective_strategy_candle_interval,
                    limit=vol_lookback + 1,
                )
                prices = [float(item[4]) for item in klines if item[4]]
                if len(prices) >= 3:
                    returns = [(curr / prev) - 1.0 for prev, curr in zip(prices[:-1], prices[1:]) if prev > 0]
                    realized_vol = pstdev(returns) if len(returns) >= 2 else 0.0
                    if realized_vol > 0:
                        vol_cap = free_quote * Decimal(str(vol_target_pct)) / Decimal("100") / Decimal(str(realized_vol))
                        capped_quote = min(capped_quote, vol_cap)
            except Exception:
                pass

        if capped_quote <= 0:
            raise ExecutionBlockedError("Risk block: quote amount resolved to zero after risk limits.")
        return capped_quote

    async def _execute_sell(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        request_id: str | None = None,
        scope: TenantScope | None = None,
    ) -> Trade:
        if scope is None:
            scope = TenantScope(tenant_id="local")
        tenant_id = scope.tenant_id
        set_database_tenant(db, tenant_id)
        rules = snapshot.rules
        target_quantity = Decimal(str(snapshot.position_quantity))
        idempotency_key = self._build_idempotency_key(snapshot, "SELL", request_id=request_id, tenant_id=tenant_id)
        client_order_id = self._build_client_order_id(idempotency_key, "SELL")
        account_scope = self._current_execution_account_scope()
        execution_request = self._register_execution_request(
            db,
            snapshot,
            action="SELL",
            account_scope=account_scope,
            idempotency_key=idempotency_key,
            client_order_id=client_order_id,
            tenant_id=tenant_id,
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
                            f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
                        )
                    else:
                        status = "FILLED"
                        exchange_order_id = str(order.get("order") or order.get("deal"))
                        notes = (
                            f"Live MT5 market sell on {snapshot.execution_symbol} | "
                            f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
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
                        f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
                    )
                is_dry_run = False
            else:
                sell_quantity = round_step_size(target_quantity, rules.step_size)
                if sell_quantity < rules.min_qty:
                    raise ValueError(
                        f"Position {decimal_to_string(sell_quantity)} is below minimum sell quantity {decimal_to_string(rules.min_qty)}."
                    )
                executed_quantity = float(sell_quantity)
                if str(getattr(self.settings, "strategy_config_track", "") or "") == "user_paper":
                    average_price = paper_fill_price(snapshot.latest_price, "SELL", self.settings).price
                else:
                    average_price = snapshot.latest_price
                cummulative_quote_qty = average_price * executed_quantity
                status = "SIMULATED"
                exchange_order_id = None
                notes = (
                    f"Dry run market sell using {snapshot.market_data_provider} market data on {snapshot.execution_symbol} | "
                    f"signal={snapshot.signal_symbol} | strategies: {self._strategy_note(snapshot)}"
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
                tenant_id=tenant_id,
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
                slippage_pct=self._slippage_pct(snapshot.latest_price, average_price),
                fee_amount=fee_amount,
                entry_stop_loss=snapshot.stop_loss,
                entry_take_profit=snapshot.take_profit,
                strategy_weights=self._strategy_weights_json(snapshot),
                strategy_config_id=getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None),
                signal_engine_direction=snapshot.signal_engine_direction,
                signal_engine_confidence=snapshot.signal_engine_confidence,
                confidence=snapshot.confidence,
                equity_before=equity_before,
                equity_after=await self._estimate_equity(snapshot),
                realized_pnl=realized_pnl,
                realized_pnl_pct=realized_pnl_pct,
                outcome=self._resolve_trade_outcome_label(realized_pnl),
                reconciliation_status=("QUEUED" if status == "QUEUED" else ("PENDING" if self.settings.can_place_live_orders else "SKIPPED")),
                is_dry_run=is_dry_run,
                notes=notes,
            )
            db.add(trade)
            db.commit()
            db.refresh(trade)
            _config_id = getattr(snapshot, "strategy_config_id", None) or getattr(self.settings, "strategy_config_id", None)
            db.add(
                SignalJournal(
                    tenant_id=tenant_id,
                    trade_id=trade.id,
                    symbol=snapshot.signal_symbol,
                    signal="SELL",
                    direction=snapshot.signal_engine_direction,
                    confidence=snapshot.signal_engine_confidence,
                    candle_snapshot=self._candle_snapshot_json(snapshot),
                    news_context=self._news_context_json(snapshot),
                    strategy_config_id=_config_id,
                    strategy_config_version=self._strategy_config_version(db, _config_id),
                    model_version=Path(self.settings.signal_model_path).name,
                    signal_engine_key=getattr(self.settings, "signal_engine_key", None),
                    strategy_execution_mode=getattr(self.settings, "strategy_execution_mode", None),
                    outcome=trade.outcome,
                )
            )
            db.commit()
            if status != "QUEUED":
                self.strategy_attribution.close_open(db, exit_trade=trade)
                from app.models import PositionManagementState
                _states = db.scalars(
                    select(PositionManagementState).where(
                        PositionManagementState.execution_symbol == snapshot.execution_symbol,
                        PositionManagementState.tenant_id == tenant_id,
                    )
                ).all()
                for _state in _states:
                    _entry_journal = db.scalar(select(SignalJournal).where(SignalJournal.trade_id == _state.entry_trade_id))
                    if _entry_journal is not None:
                        _entry_journal.outcome = trade.outcome
                        db.add(_entry_journal)
                db.commit()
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

    def _extract_free_balance(self, account_payload: dict[str, Any], asset: str) -> Decimal:
        for balance in account_payload.get("balances", []):
            if balance["asset"] == asset:
                return Decimal(balance["free"])
        return Decimal("0")

    async def _record_execution_cost_observation(
        self,
        db: Session,
        snapshot: MarketSnapshot,
        trade: Trade,
    ) -> None:
        """Persist TCA only for confirmed live fills; telemetry must never fail an order path."""
        if trade.is_dry_run or trade.status != "FILLED" or not trade.quote_amount:
            return
        try:
            if self.settings.effective_execution_provider == "mt5":
                state = await self.mt5.get_symbol_market_state(snapshot.execution_symbol)
                bid = float(state.get("bid") or 0.0)
                ask = float(state.get("ask") or 0.0)
                mid = (bid + ask) / 2.0 if bid > 0 and ask > 0 else 0.0
                spread_bps = ((ask - bid) / mid * 10000.0) if mid > 0 else 0.0
            else:
                state = await self.binance.get_symbol_market_state(snapshot.execution_symbol)
                spread_bps = max(0.0, float(state.get("spread_pct") or 0.0) * 100.0)
            fee_bps = max(0.0, float(trade.fee_amount or 0.0) / float(trade.quote_amount) * 10000.0)
            ExecutionCostService.record(
                db,
                scope=TenantScope(tenant_id=trade.tenant_id),
                provider=self.settings.effective_execution_provider,
                execution_symbol=snapshot.execution_symbol,
                session_label=snapshot.pro_analysis_session_name,
                spread_bps=spread_bps,
                slippage_bps=max(0.0, float(trade.slippage_pct or 0.0) * 100.0),
                fee_bps=fee_bps,
            )
            db.commit()
        except Exception:
            db.rollback()

    async def _ensure_binance_protection_orders(
        self,
        execution_symbol: str,
        position_quantity: Decimal,
        stop_loss: float | None,
    ) -> str:
        if position_quantity <= 0:
            return "skipped"
        try:
            open_orders = await self.binance.get_open_orders(execution_symbol)
            has_stop = any(str(item.get("type", "")).upper() in {"STOP_LOSS", "STOP_LOSS_LIMIT"} for item in open_orders)
            if has_stop:
                return "existing-stop"

            if stop_loss is None:
                market_state = await self.binance.get_symbol_market_state(execution_symbol)
                reference = float(market_state.get("mid") or market_state.get("bid") or 0.0)
                if reference <= 0:
                    return "skipped"
                stop_price = Decimal(str(reference * 0.98))
            else:
                stop_price = Decimal(str(stop_loss))
            limit_price = stop_price * Decimal("0.999")
            await self.binance.place_stop_loss_limit_sell(
                symbol=execution_symbol,
                quantity=position_quantity,
                stop_price=stop_price,
                limit_price=limit_price,
                client_order_id=self._build_client_order_id(f"{execution_symbol}:stop:{datetime.now(UTC).timestamp()}", "SELL"),
            )
            return "stop-placed"
        except Exception as exc:
            return f"stop-watchdog-error:{str(exc)[:80]}"

    def list_recent_trades(self, db: Session, limit: int = 20, tenant_id: str | None = None) -> list[Trade]:
        statement = select(Trade)
        if tenant_id is not None:
            statement = statement.where(Trade.tenant_id == tenant_id)
        statement = statement.order_by(desc(Trade.created_at)).limit(limit)
        return list(db.scalars(statement))

    def get_ml_status(self) -> dict[str, Any]:
        status = self.ml_service.status()
        status["enabled"] = bool(self.settings.ml_enabled)
        status["override_strategy"] = bool(self.settings.ml_override_strategy)
        return status

    def train_ml_model(self, db: Session) -> dict[str, Any]:
        trades = list(
            db.scalars(
                select(Trade)
                .where(Trade.side.in_(["BUY", "SELL"]), Trade.status.in_(["FILLED", "SIMULATED"]))
                .order_by(desc(Trade.created_at))
                .limit(max(100, int(self.settings.ml_training_trade_limit)))
            )
        )
        metrics = self.ml_service.train_from_trades(
            trades=trades,
            min_samples=max(5, int(self.settings.ml_min_training_samples)),
            epochs=max(20, int(self.settings.ml_training_epochs)),
            learning_rate=max(0.001, float(self.settings.ml_learning_rate)),
        )
        return metrics

    def list_execution_journal(
        self,
        db: Session,
        limit: int = 100,
        symbol: str | None = None,
        reconciliation_status: str | None = None,
        since: datetime | None = None,
        tenant_id: str | None = None,
    ) -> list[Trade]:
        capped_limit = max(1, min(limit, 500))
        statement = select(Trade)

        if tenant_id is not None:
            statement = statement.where(Trade.tenant_id == tenant_id)

        if symbol:
            symbol_value = symbol.strip()
            statement = statement.where(
                or_(
                    Trade.symbol == symbol_value,
                    Trade.signal_symbol == symbol_value,
                    Trade.execution_symbol == symbol_value,
                )
            )

        if reconciliation_status:
            statement = statement.where(Trade.reconciliation_status == reconciliation_status.strip().upper())

        if since is not None:
            statement = statement.where(Trade.created_at >= since)

        statement = statement.order_by(desc(Trade.created_at)).limit(capped_limit)
        return list(db.scalars(statement))

    def list_signal_journals(
        self,
        db: Session,
        limit: int = 100,
        symbol: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        tenant_id: str | None = None,
    ) -> list[SignalJournal]:
        capped_limit = max(1, min(limit, 500))
        statement = select(SignalJournal)
        if tenant_id is not None:
            statement = statement.where(SignalJournal.tenant_id == tenant_id)
        if symbol:
            statement = statement.where(SignalJournal.symbol == symbol.strip())
        if since is not None:
            statement = statement.where(SignalJournal.created_at >= since)
        if until is not None:
            statement = statement.where(SignalJournal.created_at <= until)
        statement = statement.order_by(desc(SignalJournal.created_at)).limit(capped_limit)
        return list(db.scalars(statement))

    async def reconcile_broker_state(self, db: Session) -> dict[str, Any]:
        if not self.settings.can_place_live_orders:
            return {
                "status": "skipped",
                "reason": "live-orders-disabled",
            }

        if self.settings.effective_execution_provider == "binance":
            return await self._reconcile_binance_state(db)
        if self.settings.effective_execution_provider == "mt5":
            return await self._reconcile_mt5_state(db)
        raise RuntimeError(f"Unsupported execution provider for reconciliation: {self.settings.effective_execution_provider}")

    async def _reconcile_binance_state(self, db: Session) -> dict[str, Any]:
        account = await self.binance.get_account_info()
        symbol_rules = await self.binance.get_exchange_info(self.settings.trading_symbol)
        open_orders = await self.binance.get_open_orders(self.settings.trading_symbol)
        fills = await self.binance.get_recent_fills(self.settings.trading_symbol, limit=50)

        base_free = self._extract_free_balance(account, symbol_rules.base_asset)
        quote_free = self._extract_free_balance(account, symbol_rules.quote_asset)
        self._broker_positions[self.settings.trading_symbol] = float(base_free)
        self._broker_open_orders[self.settings.trading_symbol] = open_orders

        stop_types = {"STOP_LOSS", "STOP_LOSS_LIMIT", "TAKE_PROFIT", "TAKE_PROFIT_LIMIT"}
        orphaned_stops = [
            {
                "symbol": order.get("symbol"),
                "order_id": order.get("orderId"),
                "type": order.get("type"),
                "status": order.get("status"),
            }
            for order in open_orders
            if order.get("type") in stop_types and base_free <= 0
        ]

        failed_requests = list(
            db.scalars(
                select(ExecutionRequest)
                .where(ExecutionRequest.status == "FAILED")
                .order_by(desc(ExecutionRequest.created_at))
                .limit(20)
            )
        )
        rejected_orders = [
            {
                "client_order_id": item.client_order_id,
                "execution_symbol": item.execution_symbol,
                "error": item.error,
                "created_at": item.created_at.isoformat(),
            }
            for item in failed_requests
        ]

        self._persist_position_journal(
            db,
            provider="binance",
            execution_symbol=self.settings.trading_symbol,
            quantity=float(base_free),
            raw_payload={
                "balances": {
                    symbol_rules.base_asset: decimal_to_string(base_free),
                    symbol_rules.quote_asset: decimal_to_string(quote_free),
                },
                "open_orders": open_orders,
            },
        )
        self._persist_fill_journal_entries(db, provider="binance", execution_symbol=self.settings.trading_symbol, fills=fills)
        self._update_trade_reconciliation_status(db, fills=fills, open_orders=open_orders)

        protection_status = "not-needed"
        if base_free > 0:
            protection_status = await self._ensure_binance_protection_orders(
                execution_symbol=self.settings.trading_symbol,
                position_quantity=base_free,
                stop_loss=None,
            )

        return {
            "status": "ok",
            "provider": "binance",
            "balances": {
                symbol_rules.base_asset: decimal_to_string(base_free),
                symbol_rules.quote_asset: decimal_to_string(quote_free),
            },
            "positions": [
                {
                    "symbol": self.settings.trading_symbol,
                    "broker_quantity": decimal_to_string(base_free),
                    "journal_quantity": decimal_to_string(Decimal(str(self._get_journal_position_quantity_for_symbol(db, self.settings.trading_symbol)))),
                    "mismatch": False,
                }
            ],
            "open_orders": open_orders,
            "fills": fills,
            "rejected_orders": rejected_orders,
            "orphaned_stops": orphaned_stops,
            "protection_watchdog": protection_status,
        }

    async def _reconcile_mt5_state(self, db: Session) -> dict[str, Any]:
        account = await self.mt5.get_account_info()
        symbol = self.settings.mt5_symbol
        open_orders = await self.mt5.get_open_orders(symbol)
        deals = await self.mt5.get_recent_deals(lookback_hours=24)
        open_volume = await self.mt5.get_open_position_volume(symbol)
        self._broker_positions[symbol] = float(open_volume)
        self._broker_open_orders[symbol] = open_orders

        local_position = Decimal(str(self._get_journal_position_quantity_for_symbol(db, self._get_signal_symbol(symbol))))
        broker_position = Decimal(str(open_volume))
        mismatch = abs(local_position - broker_position) > Decimal("0.000001")

        stop_markers = {"sl", "tp", "stop", "stoplimit"}
        orphaned_stops = [
            {
                "symbol": order.get("symbol"),
                "ticket": order.get("ticket"),
                "type": order.get("type"),
            }
            for order in open_orders
            if any(marker in str(order.get("type", "")).lower() for marker in stop_markers) and broker_position <= 0
        ]

        failed_requests = list(
            db.scalars(
                select(ExecutionRequest)
                .where(ExecutionRequest.status == "FAILED")
                .order_by(desc(ExecutionRequest.created_at))
                .limit(20)
            )
        )
        rejected_orders = [
            {
                "client_order_id": item.client_order_id,
                "execution_symbol": item.execution_symbol,
                "error": item.error,
                "created_at": item.created_at.isoformat(),
            }
            for item in failed_requests
        ]

        self._persist_position_journal(
            db,
            provider="mt5",
            execution_symbol=symbol,
            quantity=float(open_volume),
            raw_payload={"account": account, "open_orders": open_orders},
        )
        self._persist_fill_journal_entries(db, provider="mt5", execution_symbol=symbol, fills=deals)
        self._update_trade_reconciliation_status(db, fills=deals, open_orders=open_orders)

        return {
            "status": "ok",
            "provider": "mt5",
            "balances": {
                "equity": float(account.get("equity", 0.0) or 0.0),
                "balance": float(account.get("balance", 0.0) or 0.0),
            },
            "positions": [
                {
                    "symbol": symbol,
                    "broker_quantity": float(open_volume),
                    "local_quantity": float(local_position),
                    "mismatch": mismatch,
                }
            ],
            "open_orders": open_orders,
            "fills": deals,
            "rejected_orders": rejected_orders,
            "orphaned_stops": orphaned_stops,
        }

    def _persist_fill_journal_entries(
        self,
        db: Session,
        provider: str,
        execution_symbol: str,
        fills: list[dict[str, Any]],
    ) -> None:
        for item in fills:
            broker_fill_id = str(item.get("id") or item.get("ticket") or item.get("order") or item.get("time"))
            if not broker_fill_id:
                continue
            existing = db.scalar(
                select(BrokerFillJournal).where(
                    BrokerFillJournal.provider == provider,
                    BrokerFillJournal.execution_symbol == execution_symbol,
                    BrokerFillJournal.broker_fill_id == broker_fill_id,
                )
            )
            if existing is not None:
                continue
            row = BrokerFillJournal(
                provider=provider,
                execution_symbol=execution_symbol,
                broker_fill_id=broker_fill_id,
                side=str(item.get("side") or item.get("type") or "")[:8] or None,
                quantity=float(item.get("qty") or item.get("volume") or item.get("executedQty") or 0.0) or None,
                price=float(item.get("price") or 0.0) or None,
                raw_payload=json.dumps(item, default=str),
            )
            db.add(row)
        db.commit()

    def _persist_position_journal(
        self,
        db: Session,
        provider: str,
        execution_symbol: str,
        quantity: float,
        raw_payload: dict[str, Any],
    ) -> None:
        row = BrokerPositionJournal(
            provider=provider,
            execution_symbol=execution_symbol,
            quantity=float(quantity),
            raw_payload=json.dumps(raw_payload, default=str),
        )
        db.add(row)
        db.commit()

    async def hydrate_authoritative_state(self, db: Session) -> dict[str, Any]:
        if not self.settings.can_place_live_orders:
            return {"status": "skipped", "reason": "live-orders-disabled"}
        return await self.reconcile_broker_state(db)

    def _update_trade_reconciliation_status(
        self,
        db: Session,
        fills: list[dict[str, Any]],
        open_orders: list[dict[str, Any]],
    ) -> None:
        fill_ids = {
            str(item.get("orderId") or item.get("order") or item.get("ticket") or item.get("id") or "")
            for item in fills
            if (item.get("orderId") or item.get("order") or item.get("ticket") or item.get("id"))
        }
        open_ids = {
            str(item.get("orderId") or item.get("order") or item.get("ticket") or "")
            for item in open_orders
            if (item.get("orderId") or item.get("order") or item.get("ticket"))
        }

        trades = list(
            db.scalars(
                select(Trade)
                .where(Trade.exchange_order_id.is_not(None), Trade.reconciliation_status == "PENDING")
                .order_by(desc(Trade.created_at))
                .limit(200)
            )
        )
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


def trade_to_dict(trade: Trade | None) -> dict[str, Any] | None:
    if trade is None:
        return None
    return {
        "id": trade.id,
        "symbol": trade.symbol,
        "signal_symbol": trade.signal_symbol or trade.symbol,
        "execution_symbol": trade.execution_symbol or trade.symbol,
        "side": trade.side,
        "quantity": trade.quantity,
        "price": trade.price,
        "intended_price": trade.intended_price,
        "fill_price": trade.fill_price,
        "slippage_pct": trade.slippage_pct,
        "fee_amount": trade.fee_amount,
        "quote_amount": trade.quote_amount,
        "rsi_value": trade.rsi_value,
        "entry_stop_loss": trade.entry_stop_loss,
        "entry_take_profit": trade.entry_take_profit,
        "strategy_weights": trade.strategy_weights,
        "confidence": trade.confidence,
        "equity_before": trade.equity_before,
        "equity_after": trade.equity_after,
        "realized_pnl": trade.realized_pnl,
        "realized_pnl_pct": trade.realized_pnl_pct,
        "outcome": trade.outcome,
        "broker_position_id": trade.broker_position_id,
        "reconciliation_status": trade.reconciliation_status,
        "status": trade.status,
        "is_dry_run": trade.is_dry_run,
        "notes": trade.notes,
        "created_at": trade.created_at.isoformat(),
    }
