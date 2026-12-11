"""SMC, pivot-breakout and sentiment-bias stop at structure, not at 1 ATR."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _structural_levels


def context_for(
    closes: list[float],
    highs: list[float],
    lows: list[float],
    volumes: list[float],
    opens: list[float] | None = None,
) -> StrategyContext:
    return StrategyContext(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=volumes,
        timeframe="1h",
        atr_pct=_atr_pct(highs, lows, closes),
        price=closes[-1],
        opens=opens,
    )


def module(name: str, settings: Settings | None = None):
    return StrategyEngine(settings or Settings())._strategy_modules[name]


def test_structural_levels_put_the_stop_beyond_the_level_and_the_target_at_two_r() -> None:
    atr_abs = 1.0

    buy_stop, buy_target = _structural_levels("BUY", 100.0, 98.0, atr_abs)
    sell_stop, sell_target = _structural_levels("SELL", 100.0, 102.0, atr_abs)

    assert buy_stop < 98.0
    assert round(buy_target - 100.0, 5) == round(2 * (100.0 - buy_stop), 5)
    assert sell_stop > 102.0
    assert round(100.0 - sell_target, 5) == round(2 * (sell_stop - 100.0), 5)


def test_smart_money_stop_sits_below_the_grab_wick() -> None:
    r = random.Random(3)
    closes = [100.0 + r.gauss(0, 0.05) for _ in range(40)]
    closes += [100.0 - r.gauss(0, 0.02) for _ in range(10)]
    # Last bar sweeps the 25-bar low and closes back up: a liquidity grab.
    closes[-1] = 100.1
    highs = [c + 0.05 for c in closes]
    lows = [c - 0.05 for c in closes]
    lows[-1] = 98.6
    volumes = [100.0] * len(closes)

    signal = module("smart-money-concepts").evaluate(
        context_for(closes, highs, lows, volumes, opens=[closes[0]] + closes[:-1])
    )

    assert signal.action == "BUY"
    assert signal.stop_loss is not None and signal.stop_loss < 98.6
    assert signal.take_profit is not None
    assert round(signal.take_profit - signal.entry_price, 5) == round(
        2 * (signal.entry_price - signal.stop_loss), 5
    )


def test_sentiment_stop_sits_beyond_the_ten_bar_swing() -> None:
    r = random.Random(5)
    closes = [100.0 + r.gauss(0, 0.05) for _ in range(60)]
    closes[-1] = 100.4
    highs = [c + 0.05 for c in closes]
    lows = [c - 0.05 for c in closes]
    lows[-4] = 99.2
    volumes = [100.0] * len(closes)

    signal = module("sentiment-bias", Settings(news_sentiment_bias="0.6")).evaluate(
        context_for(closes, highs, lows, volumes, opens=[closes[0]] + closes[:-1])
    )

    assert signal.action == "BUY"
    assert signal.stop_loss is not None and signal.stop_loss < 99.2
    assert signal.take_profit is not None and signal.take_profit > signal.entry_price


def test_pivot_breakout_keeps_its_risk_inside_two_atr() -> None:
    """A break with a volume spike fires with a bounded structural stop."""
    signals = []
    for seed in range(1, 40):
        r = random.Random(seed)
        closes = [100.0]
        for _ in range(99):
            closes.append(closes[-1] * (1.0 + r.gauss(0, 0.001)))
        closes[-1] = closes[-2] * 1.001
        highs = [c * 1.001 for c in closes]
        lows = [c * 0.999 for c in closes]
        volumes = [100.0] * 99 + [900.0]
        context = context_for(closes, highs, lows, volumes, opens=[closes[0]] + closes[:-1])
        signal = module("pivot-breakout").evaluate(context)
        if signal.action in {"BUY", "SELL"}:
            signals.append((context, signal))

    assert signals, "a break with a volume spike must produce a pivot signal"
    for context, signal in signals:
        atr_abs = max(context.atr_pct * context.price, 1e-9)
        stop_distance = abs(signal.entry_price - signal.stop_loss)
        risk = max(stop_distance, 0.25 * atr_abs)
        assert stop_distance / atr_abs <= 2.0 + 1e-6
        if signal.action == "BUY":
            assert signal.stop_loss < signal.entry_price
        else:
            assert signal.stop_loss > signal.entry_price
        assert abs(abs(signal.take_profit - signal.entry_price) - 2 * risk) <= 1e-4


def test_pivot_breakout_refuses_a_chase() -> None:
    """A 1 % jump bar is a chase; the old code returned a stop on the winning side."""
    r = random.Random(16)
    closes = [100.0]
    for _ in range(99):
        closes.append(closes[-1] * (1.0 + r.gauss(0, 0.002)))
    closes[-1] = closes[-2] * 1.01
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    volumes = [100.0] * 99 + [900.0]

    signal = module("pivot-breakout").evaluate(
        context_for(closes, highs, lows, volumes, opens=[closes[0]] + closes[:-1])
    )

    assert signal.action == "HOLD"
    assert signal.stop_loss is None
    assert "chase" in signal.entry_rule or "run past" in signal.entry_rule
