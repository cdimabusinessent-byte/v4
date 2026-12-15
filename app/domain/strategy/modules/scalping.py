from __future__ import annotations

from statistics import mean

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema
from app.domain.strategy.types import StrategySignal


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        volumes = context.volumes
        atr_pct = context.atr_pct
        ema_fast = _ema(closes, 5)
        ema_slow = _ema(closes, 13)
        vol_ratio = volumes[-1] / max(mean(volumes[-20:]), 1e-9)
        # Cost guard: a 1m scalp cannot pay a spread that is a big share of ATR.
        if context.spread_pct is not None and context.spread_pct > atr_pct * 0.25:
            return _build_signal(
                "scalping",
                "HOLD",
                0.2,
                closes[-1],
                atr_pct,
                "Spread is more than 25% of ATR; the edge cannot cover the cost.",
                "Wait for a tighter spread or a wider range.",
            )
        gap = abs(ema_fast - ema_slow) / max(closes[-1], 1e-9)
        # Micro momentum needs separation and volume. Without them a fast EMA
        # cross is noise, so stay flat.
        if gap < (atr_pct * 0.25) or vol_ratio < 1.0:
            return _build_signal(
                "scalping",
                "HOLD",
                0.2,
                closes[-1],
                atr_pct,
                "No micro EMA separation or volume impulse; no scalp view.",
                "Wait for separation of at least 0.25 ATR with volume above average.",
            )
        fast_tf_bonus = 0.1 if context.timeframe in {"1m", "5m", "15m"} else 0.0
        confidence = min(0.9, 0.3 + fast_tf_bonus + max(0, vol_ratio - 1.0) * 0.15)
        action = "BUY" if ema_fast > ema_slow else "SELL" if ema_fast < ema_slow else "HOLD"
        return _build_signal(
            "scalping",
            action,
            confidence,
            closes[-1],
            atr_pct,
            "Entry on micro EMA momentum with volume confirmation.",
            "Exit quickly on momentum loss or SL/TP.",
        )

    return CallableStrategyModule("scalping", evaluate)