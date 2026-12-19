"""Every traded timeframe needs two strategies, or the quorum keeps it flat."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def make_series(seed: int, drift: float = 0.0, n: int = 280, vol: float = 0.0012) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def actions(engine: StrategyEngine, data: dict[str, list[float]], timeframe: str) -> list[str]:
    return [
        engine.evaluate({key: values[: index + 1] for key, values in data.items()}, timeframe).action
        for index in range(60, len(data["closes"]))
    ]


def test_every_traded_timeframe_has_two_declared_strategies() -> None:
    engine = StrategyEngine(Settings())

    for timeframe in ("1m", "5m", "15m", "1h", "4h", "1d"):
        declared = [
            item["name"]
            for item in engine.STRATEGY_DEFINITIONS
            if timeframe in item["supported_timeframes"]
        ]
        assert len(declared) >= 2, (timeframe, declared)


def test_1d_trades_a_trend_and_stays_flat_on_a_random_walk() -> None:
    engine = StrategyEngine(Settings())

    up = actions(engine, make_series(2, drift=0.00035), "1d")
    down = actions(engine, make_series(3, drift=-0.00035), "1d")
    flat = actions(engine, make_series(1), "1d")

    assert up.count("BUY") > 0, "1d must produce a measured entry on a trend"
    # Trend-following is long-only: no SELL on down-trends.
    assert down.count("BUY") == 0
    assert flat.count("BUY") == 0 and flat.count("SELL") == 0
