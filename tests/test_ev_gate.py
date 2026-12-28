"""Phase 2: the cost-aware expected-value gate."""

from __future__ import annotations

import random

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def make_series(seed: int, n: int = 280, drift: float = 0.0006) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, 0.0012)))
    highs = [c * (1 + abs(r.gauss(0, 0.0006))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, 0.0006))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def windows(data: dict[str, list[float]], start: int = 60, stop: int = 280):
    for index in range(start, stop):
        yield {key: values[: index + 1] for key, values in data.items()}


def test_high_cost_blocks_a_trade_and_reports_the_reason() -> None:
    engine = StrategyEngine(Settings(news_sentiment_bias="0"))
    # A drifting series produces directional entries; a flat random walk no
    # longer does after trend-following became long-only.
    data = make_series(2, drift=0.00035)

    blocked = 0
    for window in windows(data):
        decision = engine.evaluate(window, "1h", cost_bps=500.0)
        if decision.action == "HOLD" and decision.block_reason and "EV" in decision.block_reason:
            blocked += 1
            assert decision.stop_loss is None
            assert decision.ev_bps is not None and decision.ev_bps < 0

    assert blocked > 0


def test_low_cost_keeps_the_ev_positive() -> None:
    engine = StrategyEngine(Settings(news_sentiment_bias="0"))
    data = make_series(2, drift=0.00035)

    decisions = [engine.evaluate(window, "1h", cost_bps=0.5) for window in windows(data)]
    entries = [decision for decision in decisions if decision.action in {"BUY", "SELL"}]

    assert entries
    gated_entries = 0
    for decision in entries:
        assert decision.block_reason is None
        if decision.ev_bps is None:
            # RSI signals are trusted on measured accuracy and bypass the EV gate.
            continue
        gated_entries += 1
        assert decision.ev_bps > 0
    assert gated_entries > 0


def test_default_cost_comes_from_the_configured_fallback() -> None:
    engine = StrategyEngine(Settings(news_sentiment_bias="0"))

    expected = Settings(news_sentiment_bias="0").backtest_spread_bps + Settings(news_sentiment_bias="0").backtest_slippage_bps

    assert engine._effective_cost_bps(None) == expected
    assert engine._effective_cost_bps(12.5) == 12.5
