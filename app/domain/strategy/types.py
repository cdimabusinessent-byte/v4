"""Shared value objects for strategy signals and decisions.

This module is the single home for the signal types. ``app.services.strategy_engine``
re-exports these names until the legacy module is retired.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class StrategySignal:
    name: str
    action: str
    confidence: float
    entry_price: float | None
    stop_loss: float | None
    take_profit: float | None
    entry_rule: str
    exit_rule: str


@dataclass(slots=True)
class StrategyDecision:
    action: str
    confidence: float
    stop_loss: float | None
    take_profit: float | None
    selected_strategies: list[StrategySignal]
    all_strategies: list[StrategySignal]
    regime: str
