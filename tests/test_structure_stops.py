"""SMC, pivot-breakout and sentiment-bias stop at structure, with one shared guard."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_structural_signal, _structural_levels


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


def wide_range_series(swing_low: float, swing_high: float, last_close: float) -> dict[str, list[float]]:
    """A series with an ATR near 1.0 on a price near 100, so ATR and points match."""
    r = random.Random(7)
    closes = [100.0 + r.gauss(0, 0.05) for _ in range(60)]
    closes[-1] = last_close
    closes[-4] = swing_low
    closes[-2] = swing_high
    highs = [c + 0.5 for c in closes]
    lows = [c - 0.5 for c in closes]
    lows[-4] = swing_low
    highs[-2] = swing_high
    volumes = [100.0] * len(closes)
    return {"opens": [closes[0]] + closes[:-1], "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def test_structural_levels_put_the_stop_beyond_the_level_and_the_target_at_two_r() -> None:
    buy_stop, buy_target = _structural_levels("BUY", 100.0, 98.0, 1.0)
    sell_stop, sell_target = _structural_levels("SELL", 100.0, 102.0, 1.0)

    assert buy_stop < 98.0
    assert round(buy_target - 100.0, 5) == round(2 * (100.0 - buy_stop), 5)
    assert sell_stop > 102.0
    assert round(100.0 - sell_target, 5) == round(2 * (sell_stop - 100.0), 5)


def test_the_shared_guard_refuses_a_wrong_side_level_and_a_stop_beyond_the_cap() -> None:
    wide = _build_structural_signal("probe", "BUY", 0.6, 100.0, 0.01, 1.0, 95.0, "entry", "exit")
    wrong_side = _build_structural_signal("probe", "SELL", 0.6, 100.0, 0.01, 1.0, 99.0, "entry", "exit")
    inside = _build_structural_signal("probe", "BUY", 0.6, 100.0, 0.01, 1.0, 98.8, "entry", "exit")

    assert wide.action == "HOLD" and "ATR cap" in wide.entry_rule
    assert wrong_side.action == "HOLD" and "winning side" in wrong_side.entry_rule
    assert inside.action == "BUY" and inside.stop_loss is not None and inside.stop_loss < 98.8


def test_smart_money_stop_sits_below_the_grab_wick() -> None:
    """The sweep is on bar -2 and the displacement on bar -1."""
    r = random.Random(3)
    closes = [100.2 + r.gauss(0, 0.02) for _ in range(60)]
    closes[-3] = 100.1
    closes[-2] = 100.2  # sweep bar closes back inside, above the prior close
    closes[-1] = 100.8  # displacement bar follows through, away from its low
    highs = [c + 0.5 for c in closes]
    lows = [c - 0.5 for c in closes]
    lows[-2] = 99.55  # the sweep wick, just under the 25-bar low
    highs[-2] = 100.6
    lows[-1] = 100.4
    highs[-1] = 101.0
    volumes = [100.0] * len(closes)

    signal = module("smart-money-concepts").evaluate(
        context_for(closes, highs, lows, volumes, opens=[closes[0]] + closes[:-1])
    )

    assert signal.action == "BUY"
    assert signal.stop_loss is not None and signal.stop_loss < 99.55
    assert signal.take_profit is not None
    assert round(signal.take_profit - signal.entry_price, 3) == round(
        2 * (signal.entry_price - signal.stop_loss), 3
    )


def test_sentiment_stop_sits_beyond_the_ten_bar_swing() -> None:
    data = wide_range_series(swing_low=99.4, swing_high=100.2, last_close=100.4)

    signal = module("sentiment-bias", Settings(news_sentiment_bias="0.6")).evaluate(
        context_for(data["closes"], data["highs"], data["lows"], data["volumes"], opens=data["opens"])
    )

    assert signal.action == "BUY"
    assert signal.stop_loss is not None and signal.stop_loss < 99.4
    assert signal.take_profit is not None and signal.take_profit > signal.entry_price


def test_sentiment_is_flat_when_the_swing_stop_is_beyond_the_cap() -> None:
    data = wide_range_series(swing_low=90.0, swing_high=100.2, last_close=100.4)

    signal = module("sentiment-bias", Settings(news_sentiment_bias="0.6")).evaluate(
        context_for(data["closes"], data["highs"], data["lows"], data["volumes"], opens=data["opens"])
    )

    assert signal.action == "HOLD"
    assert signal.stop_loss is None
    assert "ATR cap" in signal.entry_rule


def test_pivot_breakout_keeps_its_risk_inside_the_atr_cap() -> None:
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
        assert stop_distance / atr_abs <= 4.5 + 1e-6
        if signal.action == "BUY":
            assert signal.stop_loss < signal.entry_price
        else:
            assert signal.stop_loss > signal.entry_price
        assert abs(abs(signal.take_profit - signal.entry_price) - 2 * risk) <= 1e-4


def test_pivot_breakout_refuses_a_stale_or_wide_setup() -> None:
    """A 1 % jump bar leaves only stale pivots and a stop on the wrong side."""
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
    assert any(
        reason in signal.entry_rule for reason in ("ATR cap", "winning side", "stale")
    )
