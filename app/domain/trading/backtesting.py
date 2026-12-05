"""Backtesting engine with walk-forward and Monte Carlo analysis."""

from __future__ import annotations

import random
from statistics import mean, pstdev
from typing import Any

from app.config import Settings
from app.services.binance import SymbolRules

from .snapshots import MarketSnapshot


class BacktestingService:
    def __init__(self, settings: Settings, strategy_engine: Any, market_data_clients: dict[str, Any], trading_service: Any = None):
        self.settings = settings
        self.strategy_engine = strategy_engine
        self._market_data_clients = market_data_clients
        self._trading_service = trading_service

    def _get_trading_service(self) -> Any:
        if self._trading_service is None:
            raise RuntimeError("BacktestingService requires trading_service for callbacks")
        return self._trading_service

    async def run_backtest(
        self,
        history_limit: int = 1000,
        initial_balance: float = 1000.0,
        trade_amount: float | None = None,
        fee_rate: float | None = None,
        market_data_symbol: str | None = None,
    ) -> dict[str, Any]:
        return await self._get_trading_service().run_backtest(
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
        return await self._get_trading_service().run_portfolio_backtest(
            symbols=symbols,
            history_limit=history_limit,
            initial_balance=initial_balance,
        )

    def _market_data_candidates(self, symbol_override: str | None = None):
        return self._get_trading_service()._market_data_candidates(symbol_override)

    def _get_signal_symbol(self, execution_symbol: str) -> str:
        return self._get_trading_service()._get_signal_symbol(execution_symbol)

    async def _latest_price_for_symbol(self, symbol: str) -> float:
        return await self._get_trading_service()._latest_price_for_symbol(symbol)

    async def _build_symbol_returns_map(self, symbols: list[str], lookback: int) -> dict[str, list[float]]:
        return await self._get_trading_service()._build_symbol_returns_map(symbols, lookback)

    def _build_portfolio_return_series(self, exposure_map: dict[str, float], returns_map: dict[str, list[float]]) -> list[float]:
        return self._get_trading_service()._build_portfolio_return_series(exposure_map, returns_map)

    def _portfolio_loss_metrics(self, portfolio_returns: list[float], confidence: float) -> tuple[float, float]:
        return self._get_trading_service()._portfolio_loss_metrics(portfolio_returns, confidence)

    def _pearson_corr(self, left: list[float], right: list[float]) -> float | None:
        return self._get_trading_service()._pearson_corr(left, right)