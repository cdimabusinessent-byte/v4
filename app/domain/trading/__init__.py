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

# Core types always available
from .snapshots import MarketSnapshot, ExecutionBlockedError, trade_to_dict

# Optional services - imported lazily or when implemented
try:
    from .execution import ExecutionService
except ImportError:
    ExecutionService = None

try:
    from .risk import RiskService
except ImportError:
    RiskService = None

try:
    from .reconciliation import ReconciliationService
except ImportError:
    ReconciliationService = None

try:
    from .symbols import SymbolService
except ImportError:
    SymbolService = None

try:
    from .backtesting import BacktestingService
except ImportError:
    BacktestingService = None

try:
    from .service import TradingService
except ImportError:
    TradingService = None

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
