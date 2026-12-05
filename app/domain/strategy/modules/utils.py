from __future__ import annotations

from statistics import mean, pstdev
from typing import Any

from app.services.indicators import calculate_rsi
from app.services.strategy_engine import StrategySignal


def _ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    alpha = 2 / (period + 1)
    ema_val = values[0]
    for value in values[1:]:
        ema_val = (value * alpha) + (ema_val * (1 - alpha))
    return ema_val


def _macd(closes: list[float]) -> tuple[float, float]:
    fast = _ema(closes, 12)
    slow = _ema(closes, 26)
    macd = fast - slow

    macd_series: list[float] = []
    alpha_fast = 2 / (12 + 1)
    alpha_slow = 2 / (26 + 1)
    ema_fast = closes[0]
    ema_slow = closes[0]
    for value in closes:
        ema_fast = (value * alpha_fast) + (ema_fast * (1 - alpha_fast))
        ema_slow = (value * alpha_slow) + (ema_slow * (1 - alpha_slow))
        macd_series.append(ema_fast - ema_slow)

    signal = _ema(macd_series, 9)
    return macd, signal


def _atr_pct(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float:
    if len(closes) < 2:
        return 0.002
    ranges = [
        max(high - low, abs(high - prev_close), abs(low - prev_close))
        for high, low, prev_close in zip(highs[1:], lows[1:], closes[:-1])
    ]
    lookback = ranges[-period:] if len(ranges) >= period else ranges
    atr = mean(lookback) if lookback else 0.0
    return atr / max(closes[-1], 1e-9)


def _safe_rsi(closes: list[float], period: int) -> float:
    if len(closes) <= period:
        return 50.0
    return float(calculate_rsi(closes, period))


def _volatility_pct(closes: list[float], period: int = 20) -> float:
    if len(closes) <= period:
        return 0.0
    returns = [((curr / prev) - 1) for prev, curr in zip(closes[-period - 1:-1], closes[-period:]) if prev]
    return pstdev(returns) if len(returns) >= 2 else 0.0


def _build_signal(
    name: str,
    action: str,
    confidence: float,
    price: float,
    atr_pct: float,
    entry_rule: str,
    exit_rule: str,
) -> StrategySignal:
    confidence = max(0.0, min(0.99, confidence))
    stop_loss: float | None = None
    take_profit: float | None = None

    if action == "BUY":
        stop_loss = price * (1 - max(atr_pct * 1.0, 0.0015))
        take_profit = price * (1 + max(atr_pct * 2.0, 0.0030))
    elif action == "SELL":
        stop_loss = price * (1 + max(atr_pct * 1.0, 0.0015))
        take_profit = price * (1 - max(atr_pct * 2.0, 0.0030))

    return StrategySignal(
        name=name,
        action=action,
        confidence=round(confidence, 4),
        entry_price=round(price, 5),
        stop_loss=round(stop_loss, 5) if stop_loss is not None else None,
        take_profit=round(take_profit, 5) if take_profit is not None else None,
        entry_rule=entry_rule,
        exit_rule=exit_rule,
    )


def _detect_regime(closes: list[float], highs: list[float], lows: list[float], volumes: list[float]) -> str:
    ema_fast = _ema(closes, 20)
    ema_slow = _ema(closes, 50)
    atr_pct = _atr_pct(highs, lows, closes)
    volatility = _volatility_pct(closes)
    volume_spike = volumes[-1] > (mean(volumes[-20:]) * 1.6)

    if volume_spike and atr_pct > 0.004:
        return "breakout"
    if abs(ema_fast - ema_slow) / max(closes[-1], 1e-9) > 0.002:
        return "trend"
    if volatility < 0.0025:
        return "range"
    if atr_pct > 0.006:
        return "volatile"
    return "balanced"


def _weight_by_regime(signals: list[Any], regime: str) -> list[float]:
    weights_map: dict[str, dict[str, float]] = {
        "trend": {
            "trend-following": 1.4,
            "momentum": 1.3,
            "multi-timeframe-confluence": 1.2,
            "mean-reversion": 0.7,
            "grid": 0.6,
        },
        "breakout": {
            "breakout": 1.5,
            "pivot-breakout": 1.45,
            "smart-money-concepts": 1.25,
            "momentum": 1.2,
            "scalping": 1.0,
        },
        "range": {
            "mean-reversion": 1.5,
            "grid": 1.4,
            "scalping": 1.1,
            "trend-following": 0.6,
        },
        "volatile": {
            "smart-money-concepts": 1.3,
            "breakout": 1.2,
            "pattern-heuristic": 1.1,
            "grid": 0.7,
        },
        "balanced": {},
    }

    regime_weights = weights_map.get(regime, {})
    scores: list[float] = []
    for signal in signals:
        sign = 1.0 if signal.action == "BUY" else -1.0 if signal.action == "SELL" else 0.0
        weight = regime_weights.get(signal.name, 1.0)
        scores.append(sign * signal.confidence * weight)
    return scores


def _combine_risk_levels(
    selected: list[Any],
    action: str,
    price: float,
    atr_pct: float,
) -> tuple[float | None, float | None]:
    if action not in {"BUY", "SELL"}:
        return None, None

    candidates = [
        item for item in selected if item.action == action and item.stop_loss is not None and item.take_profit is not None
    ]
    if candidates:
        stop_loss = mean([item.stop_loss for item in candidates if item.stop_loss is not None])
        take_profit = mean([item.take_profit for item in candidates if item.take_profit is not None])
        return round(stop_loss, 5), round(take_profit, 5)

    if action == "BUY":
        stop_loss = price * (1 - max(atr_pct * 1.2, 0.0015))
        take_profit = price * (1 + max(atr_pct * 2.4, 0.0030))
    else:
        stop_loss = price * (1 + max(atr_pct * 1.2, 0.0015))
        take_profit = price * (1 - max(atr_pct * 2.4, 0.0030))
    return round(stop_loss, 5), round(take_profit, 5)