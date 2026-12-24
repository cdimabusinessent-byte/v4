"""Compatibility shim for the strategy engine.

The implementation lives in ``app.domain.strategy.engine`` and the strategy maths in
``app.domain.strategy.modules``. This module stays importable so existing imports keep
working; see Step 3 of the dedupe plan before adding anything here.
"""

from __future__ import annotations

from app.domain.strategy.engine import SingleStrategyEngine, StrategyEngine
from app.domain.strategy.types import StrategyDecision, StrategySignal

__all__ = ["SingleStrategyEngine", "StrategyDecision", "StrategyEngine", "StrategySignal"]
