"""TradingService facade - orchestrates all domain services."""

from __future__ import annotations

from typing import Any
from sqlalchemy.orm import Session

from app.config import Settings

from .snapshots import MarketSnapshot, ExecutionBlockedError, trade_to_dict
from .execution import ExecutionService
from .risk import RiskService
from .reconciliation import ReconciliationService
from .symbols import SymbolService
from .backtesting import BacktestingService


class TradingService:
    """Main trading service facade delegating to domain services."""
    
    def __init__(self, settings: Settings):
        self.settings = settings
        # Domain services (initialized lazily to avoid circular deps)
        self._execution: ExecutionService | None = None
        self._risk: RiskService | None = None
        self._reconciliation: ReconciliationService | None = None
        self._symbols: SymbolService | None = None
        self._backtesting: BacktestingService | None = None

    @property
    def execution(self) -> ExecutionService:
        if self._execution is None:
            # Will be initialized by the original TradingService after clients are created
            raise RuntimeError("ExecutionService not initialized - call initialize_domain_services() first")
        return self._execution

    @property
    def risk(self) -> RiskService:
        if self._risk is None:
            raise RuntimeError("RiskService not initialized - call initialize_domain_services() first")
        return self._risk

    @property
    def reconciliation(self) -> ReconciliationService:
        if self._reconciliation is None:
            raise RuntimeError("ReconciliationService not initialized - call initialize_domain_services() first")
        return self._reconciliation

    @property
    def symbols(self) -> SymbolService:
        if self._symbols is None:
            raise RuntimeError("SymbolService not initialized - call initialize_domain_services() first")
        return self._symbols

    @property
    def backtesting(self) -> BacktestingService:
        if self._backtesting is None:
            raise RuntimeError("BacktestingService not initialized - call initialize_domain_services() first")
        return self._backtesting

    def initialize_domain_services(self, binance_client: Any, mt5_client: Any, mt5_execution: Any, central_risk: Any) -> None:
        """Initialize domain services with required clients."""
        self._execution = ExecutionService(self.settings, mt5_execution, binance_client, mt5_client)
        self._risk = RiskService(self.settings, mt5_client, binance_client, central_risk)
        self._reconciliation = ReconciliationService(self.settings, mt5_client, binance_client)
        self._symbols = SymbolService(self.settings)
        self._backtesting = BacktestingService(self.settings, None, {})

    # Delegate to domain services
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

    def get_strategy_catalog(self) -> list[dict[str, Any]]:
        raise NotImplementedError("Must be implemented by full TradingService")

    def apply_strategy_governance(self, active_strategy_names: list[str]) -> None:
        raise NotImplementedError("Must be implemented by full TradingService")