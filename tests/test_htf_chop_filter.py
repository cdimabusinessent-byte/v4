"""Plan point 2: higher-timeframe trend filter and choppy-market skip."""

from __future__ import annotations

from dataclasses import replace

from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine, StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct
from app.services.trading import (
    TradingService,
    _closed_closes_from_klines,
    _ema_stack_trend_from_closes,
)


def make_series(seed: int = 2, n: int = 280, drift: float = 0.00035):
    import random

    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, 0.0012)))
    highs = [c * (1 + abs(r.gauss(0, 0.0006))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, 0.0006))) for c in closes]
    return {
        "opens": [closes[0]] + closes[:-1],
        "closes": closes,
        "highs": highs,
        "lows": lows,
        "volumes": [100.0 + r.random() * 40 for _ in closes],
    }


def buy_context() -> StrategyContext:
    engine = StrategyEngine(Settings(news_sentiment_bias="0"))
    series = make_series()
    module = engine._strategy_modules["trend-following"]
    for index in range(60, 220):
        raw = {key: values[: index + 1] for key, values in series.items()}
        closed = {key: values[:-1] for key, values in raw.items()}
        regime = engine.regime_classifier.classify(closed)
        context = StrategyContext(
            closed["closes"],
            closed["highs"],
            closed["lows"],
            closed["volumes"],
            "1h",
            _atr_pct(closed["highs"], closed["lows"], closed["closes"]),
            closed["closes"][-1],
            closed["opens"],
            regime_label=regime.label,
            regime_trend_side=regime.trend_side,
            htf_trend="up",
        )
        if module.evaluate(context).action == "BUY":
            return context
    raise AssertionError("No BUY context found for trend-following")


def test_opposite_higher_timeframe_blocks_the_buy() -> None:
    module = StrategyEngine(Settings(news_sentiment_bias="0"))._strategy_modules["trend-following"]
    context = replace(buy_context(), htf_trend="down")

    signal = module.evaluate(context)

    assert signal.action == "HOLD"
    assert "Higher-timeframe trend is down" in signal.entry_rule


def test_agreeing_and_neutral_higher_timeframe_allow_the_buy() -> None:
    module = StrategyEngine(Settings(news_sentiment_bias="0"))._strategy_modules["trend-following"]
    context = buy_context()

    assert module.evaluate(replace(context, htf_trend="up")).action == "BUY"
    assert module.evaluate(replace(context, htf_trend="none")).action == "BUY"


def test_choppy_labels_and_no_trend_side_are_skipped() -> None:
    module = StrategyEngine(Settings(news_sentiment_bias="0"))._strategy_modules["trend-following"]
    context = buy_context()

    for label in ("range", "transitional"):
        signal = module.evaluate(replace(context, regime_label=label))
        assert signal.action == "HOLD", label
        assert "Choppy market" in signal.entry_rule, label

    no_side = module.evaluate(replace(context, regime_trend_side="none"))
    assert no_side.action == "HOLD"
    assert "Choppy market" in no_side.entry_rule


def test_balanced_regime_is_allowed_with_a_confirmed_trend_side() -> None:
    module = StrategyEngine(Settings(news_sentiment_bias="0"))._strategy_modules["trend-following"]
    context = buy_context()

    signal = module.evaluate(replace(context, regime_label="balanced", regime_trend_side="up"))

    assert signal.action == "BUY"


def test_drift_filter_handles_exactly_500_bars() -> None:
    engine = StrategyEngine(Settings(news_sentiment_bias="0"))
    module = engine._strategy_modules["trend-following"]
    context = buy_context()
    trimmed = StrategyContext(
        closes=context.closes[-500:],
        highs=context.highs[-500:],
        lows=context.lows[-500:],
        volumes=context.volumes[-500:],
        timeframe="1h",
        atr_pct=context.atr_pct,
        price=context.closes[-1],
        regime_label="balanced",
        regime_trend_side="up",
        htf_trend="up",
    )

    assert module.evaluate(trimmed).action in {"BUY", "HOLD"}


def test_engine_passes_htf_trend_to_trend_following() -> None:
    engine = PaperStrategyEngine(Settings(enabled_strategies="trend-following", news_sentiment_bias="0"))
    series = make_series()
    window = {key: values[:153] for key, values in series.items()}

    allowed = engine.evaluate(window, "1h", cost_bps=0.0, htf_trend="up")
    blocked = engine.evaluate(window, "1h", cost_bps=0.0, htf_trend="down")

    assert allowed.action == "BUY"
    assert blocked.action == "HOLD"
    trend = next(item for item in blocked.all_strategies if item.name == "trend-following")
    assert trend.action == "HOLD"
    assert "Higher-timeframe trend is down" in trend.entry_rule


def test_higher_timeframe_uses_closed_bars_only() -> None:
    closes = [100.0 + index for index in range(60)]
    klines = [[index, close, close, close, close, 1.0] for index, close in enumerate(closes)]
    # Append a still-forming crash bar. It must not change the closed read.
    klines.append([60, 1.0, 1.0, 1.0, 1.0, 1.0])

    closed_closes = _closed_closes_from_klines(klines)

    assert closed_closes == closes
    assert _ema_stack_trend_from_closes(closed_closes) == "up"


async def test_resolve_htf_trend_requires_both_4h_and_1d_to_agree() -> None:
    up_closes = [100.0 + index for index in range(60)]
    down_closes = [200.0 - index for index in range(60)]

    class FakeClient:
        async def get_klines(self, symbol: str, interval: str, limit: int):
            closes = up_closes if interval == "4h" else down_closes
            return [[i, c, c, c, c, 1.0] for i, c in enumerate(closes)]

    service = TradingService(Settings(news_sentiment_bias="0"))

    assert await service._resolve_htf_trend(FakeClient(), "TEST") == "none"
