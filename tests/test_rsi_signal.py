"""Focused tests for the rsi-signal strategy module."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct


def module():
    return StrategyEngine(Settings())._strategy_modules["rsi-signal"]


def context_for(closes, highs=None, lows=None, volumes=None):
    if highs is None:
        highs = [c + 0.5 for c in closes]
    if lows is None:
        lows = [c - 0.5 for c in closes]
    if volumes is None:
        volumes = [100.0 for _ in closes]
    atr_pct = _atr_pct(highs, lows, closes)
    return StrategyContext(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=volumes,
        timeframe="1h",
        atr_pct=atr_pct,
        price=closes[-1],
        opens=[closes[0]] + closes[:-1],
    )


def _declining(n=80):
    closes = [100.0] * (n - 14) + [100.0 - i for i in range(1, 15)]
    return closes


def _rising(n=80):
    closes = [100.0] * (n - 14) + [100.0 + i for i in range(1, 15)]
    return closes


def test_rsi_long_extreme_fires_buy():
    closes = _declining()
    ctx = context_for(closes)
    signal = module().evaluate(ctx)
    assert signal.action == "BUY"
    assert signal.name == "rsi-signal"
    assert signal.stop_loss is not None and signal.stop_loss < ctx.price
    assert signal.take_profit is not None and signal.take_profit > ctx.price


def test_rsi_short_extreme_fires_sell():
    closes = _rising()
    ctx = context_for(closes)
    signal = module().evaluate(ctx)
    assert signal.action == "SELL"
    assert signal.name == "rsi-signal"
    assert signal.stop_loss is not None and signal.stop_loss > ctx.price
    assert signal.take_profit is not None and signal.take_profit < ctx.price


def test_volatility_gate_holds_on_low_atr():
    closes = _declining()
    ctx = context_for(closes)
    # Force the ATR below the floor while keeping the RSI extreme.
    ctx = StrategyContext(
        closes=ctx.closes,
        highs=ctx.highs,
        lows=ctx.lows,
        volumes=ctx.volumes,
        timeframe=ctx.timeframe,
        atr_pct=0.0005,
        price=ctx.price,
        opens=ctx.opens,
    )
    signal = module().evaluate(ctx)
    assert signal.action == "HOLD"
    assert "below" in signal.entry_rule.lower()


def test_neutral_rsi_holds():
    closes = [100.0 + (0.01 if i % 2 == 0 else -0.01) for i in range(80)]
    # Widen the last 14 bars so recent ATR is above 1.2x its own median and the
    # signal reaches the RSI branch. Closes still alternate, so RSI stays neutral.
    highs = [c + (1.5 if i >= 66 else 0.5) for i, c in enumerate(closes)]
    lows = [c - (1.5 if i >= 66 else 0.5) for i, c in enumerate(closes)]
    ctx = context_for(closes, highs=highs, lows=lows)
    signal = module().evaluate(ctx)
    assert signal.action == "HOLD"
    assert "between" in signal.entry_rule.lower()


def test_stop_one_atr_target_two_atr():
    closes = _declining()
    ctx = context_for(closes)
    signal = module().evaluate(ctx)
    atr_abs = ctx.atr_pct * ctx.price
    assert signal.stop_loss is not None and signal.take_profit is not None
    risk = abs(ctx.price - signal.stop_loss)
    reward = abs(signal.take_profit - ctx.price)
    assert abs(risk - atr_abs) < 1e-6 * ctx.price + 1e-4
    assert abs(reward - 2 * atr_abs) < 1e-6 * ctx.price + 1e-4
    assert reward >= 2.0 * risk - 1e-6
