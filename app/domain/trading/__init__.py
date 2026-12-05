"""
Trading domain package.

This package contains the decomposed trading logic organized by responsibility:
- snapshots: MarketSnapshot, ExecutionBlockedError, trade_to_dict
- execution: Order execution (BUY/SELL) with idempotency
- risk: Pre-trade risk validation and blocking
- reconciliation: Broker state reconciliation
- symbols: Execution symbol selection and volume management
- backtesting: Historical simulation and walk-forward analysis
- service: TradingService facade orchestrating all components
"""

from .snapshots import MarketSnapshot, ExecutionBlockedError, trade_to_dict
from .execution import ExecutionService
from .risk import RiskService
from .reconciliation import ReconciliationService
from .symbols import SymbolService
from .backtesting import BacktestingService
from .service import TradingService

__all__ = [
    "MarketSnapshot",
    "ExecutionBlockedError", 
    "trade_to_dict",
    "ExecutionService",
    "RiskService",
    "ReconciliationService",
    "SymbolService",
    "BacktestingService",
    "TradingService",
]