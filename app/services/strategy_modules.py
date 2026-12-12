"""Compatibility re-exports for the strategy module contract.

The implementation moved to ``app.domain.strategy.modules.base``. This module stays
importable so the legacy engine and any stragglers keep working until Step 3 of the
dedupe plan retires ``app/services/strategy_engine.py``.
"""

from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext, StrategyModule

__all__ = ["CallableStrategyModule", "StrategyContext", "StrategyModule"]
