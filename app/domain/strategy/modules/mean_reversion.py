from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _safe_rsi
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        price = closes[-1]
        rsi = _safe_rsi(closes, period=14)
        basis = mean(closes[-20:])
        std = pstdev(closes[-20:]) if len(closes) >= 20 else 0.0
        upper = basis + (2 * std)
        lower = basis - (2 * std)

        if rsi <= 32 and price <= lower:
            action = "BUY"
            confidence = 0.72
        elif rsi >= 68 and price >= upper:
            action = "SELL"
            confidence = 0.72
        else:
            action = "HOLD"
            confidence = 0.3
        return _build_signal(
            "mean-reversion",
            action,
            confidence,
            price,
            context.atr_pct,
            "Entry when RSI and Bollinger extremes signal reversion.",
            "Exit near mean reversion target or SL/TP.",
        )

    return CallableStrategyModule("mean-reversion", evaluate)