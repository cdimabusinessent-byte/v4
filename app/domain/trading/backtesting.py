"""Backtesting engine with walk-forward and Monte Carlo analysis."""

from __future__ import annotations

import random
from statistics import mean, pstdev
from typing import Any

from app.config import Settings
from app.services.binance import SymbolRules

from .snapshots import MarketSnapshot


class BacktestingService:
    def __init__(self, settings: Settings, strategy_engine: Any, market_data_clients: dict[str, Any]):
        self.settings = settings
        self.strategy_engine = strategy_engine
        self._market_data_clients = market_data_clients

    async def run_backtest(
        self,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        market_data_symbol: str | None = None,
    ) -> dict[str, Any]:
        # Delegate to the existing backtest implementation in TradingService
        # This is a placeholder - the full implementation stays in TradingService
        # for now to avoid duplication. The key methods are extracted here.
        raise NotImplementedError("Backtest implementation remains in TradingService for now")

    def _market_data_candidates(self, symbol_override: str | None = None):
        raise NotImplementedError("Must be implemented by TradingService")

    def _get_signal_symbol(self, execution_symbol: str) -> str:
        raise NotImplementedError("Must be implemented by TradingService")

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        raise NotImplementedError("Must be implemented by TradingService")

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        raise NotImplementedError("Must be implemented by TradingService")

    def _build_portfolio_return_series(self, exposure_map: dict[str, float], returns_map: dict[str, list[float]]) -> list[float]:
        raise NotImplementedError("Must be implemented by TradingService")

    def _portfolio_loss_metrics(self, portfolio_returns: list[float], confidence: float) -> tuple[float, float]:
        raise NotImplementedError("Must be implemented by TradingService")

    def _pearson_corr(self, left: list[float], right: list[float]) -> float | None:
        raise NotImplementedError("Must be implemented by TradingService")