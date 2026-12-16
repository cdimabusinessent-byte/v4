"""Phase 2: each strategy is a setup with trigger, filter and invalidation."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct


def make_series(seed: int, n: int, drift: float = 0.0, vol: float = 0.0012) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def context_for(data: dict[str, list[float]], timeframe: str = "1h") -> StrategyContext:
    atr_pct = _atr_pct(data["highs"], data["lows"], data["closes"])
    return StrategyContext(
        closes=data["closes"],
        highs=data["highs"],
        lows=data["lows"],
        volumes=data["volumes"],
        timeframe=timeframe,
        atr_pct=atr_pct,
        price=data["closes"][-1],
        opens=data["opens"],
    )


def module(name: str):
    engine = StrategyEngine(Settings())
    return engine._strategy_modules[name]


def windows(data: dict[str, list[float]], start: int = 60, stop: int = 280):
    for index in range(start, stop):
        yield index, {key: values[: index + 1] for key, values in data.items()}


def test_trend_following_fires_on_a_pullback_and_stops_at_structure() -> None:
    data = make_series(2, 280, drift=0.0006, vol=0.002)
    evaluator = module("trend-following")

    fired = []
    for index, window in windows(data):
        signal = evaluator.evaluate(context_for(window))
        if signal.action == "BUY":
            fired.append((index, signal, window))

    assert fired, "a drifting series with noise must produce at least one pullback entry"
    _index, signal, window = fired[0]
    assert signal.stop_loss is not None
    assert signal.stop_loss < min(window["lows"][-10:])
    assert signal.take_profit is not None and signal.take_profit > signal.entry_price > signal.stop_loss


def test_breakout_needs_volume_and_a_close_beyond_the_level() -> None:
    r = random.Random(4)
    closes = [100.0 + r.gauss(0, 0.05) for _ in range(120)]
    closes[-1] = max(closes) * 1.02
    highs = [c * 1.001 for c in closes]
    lows = [c * 0.999 for c in closes]
    volumes = [100.0] * 119 + [400.0]
    data = {"opens": closes, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}

    breakout = module("breakout").evaluate(context_for(data))
    quiet = module("breakout").evaluate(context_for({**data, "volumes": [100.0] * 120}))
    inside = module("breakout").evaluate(
        context_for({**data, "closes": closes[:-1] + [closes[-2]], "highs": highs[:-1] + [highs[-2]]})
    )

    assert breakout.action == "BUY"
    assert quiet.action == "HOLD"
    assert inside.action == "HOLD"


def test_mean_reversion_is_flat_in_a_trend() -> None:
    data = make_series(2, 200, drift=0.0008)

    signal = module("mean-reversion").evaluate(context_for(data))

    assert signal.action == "HOLD"
    assert "ADX" in signal.entry_rule


def test_grid_stays_flat_inside_the_band_and_uses_a_two_band_stop() -> None:
    data = make_series(3, 280, drift=0.0)
    evaluator = module("grid")

    results = []
    for _index, window in windows(data):
        context = context_for(window)
        results.append((context, evaluator.evaluate(context)))

    holds = sum(1 for _context, signal in results if signal.action == "HOLD")
    entries = [(context, signal) for context, signal in results if signal.action != "HOLD"]

    assert holds / len(results) >= 0.8
    for context, signal in entries:
        band = context.atr_pct * signal.entry_price
        assert abs(abs(signal.entry_price - signal.stop_loss) - 2.0 * band) <= band * 0.01
        assert signal.take_profit is not None


def test_engine_stays_flat_on_a_random_walk() -> None:
    engine = StrategyEngine(Settings())
    for timeframe in ("1m", "1h", "1d"):
        data = make_series(1, 280, drift=0.0)
        actions = [engine.evaluate(window, timeframe).action for _index, window in windows(data)]
        assert actions.count("BUY") == 0, timeframe
        assert actions.count("SELL") == 0, timeframe


def test_engine_trades_with_the_trend() -> None:
    engine = StrategyEngine(Settings())
    up = make_series(2, 280, drift=0.00035)
    down = make_series(3, 280, drift=-0.00035)

    up_actions = [engine.evaluate(window, "1h").action for _index, window in windows(up)]
    down_actions = [engine.evaluate(window, "1h").action for _index, window in windows(down)]

    assert up_actions.count("BUY") > up_actions.count("SELL")
    assert down_actions.count("SELL") > down_actions.count("BUY")
