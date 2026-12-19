"""Shared value objects for strategy signals and decisions.

This module is the single home for the signal types. ``app.services.strategy_engine``
re-exports these names until the legacy module is retired.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Engine-level explanations, not strategies. They must never enter calibration
# or the attribution ledger.
NON_STRATEGY_SIGNAL_NAMES: frozenset[str] = frozenset({"regime-filter", "governance-hold", "fallback-rsi"})


def is_strategy_signal(name: str) -> bool:
    return name not in NON_STRATEGY_SIGNAL_NAMES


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
    # Expected value after costs, in basis points, and why an entry was blocked.
    ev_bps: float | None = None
    block_reason: str | None = None
    # Contributor independence: pairs, their vote correlation, and the verdict.
    independence: dict[str, Any] | None = None
    # Probability used in the expected-value gate: measured hit rate when every
    # supporter has one, otherwise the mean contributor confidence.
    p_hit: float | None = None
    # Reward-to-risk ratio of the combined stop and target, when both exist.
    reward_risk_ratio: float | None = None
