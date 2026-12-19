from __future__ import annotations

import math
from statistics import mean, pstdev
from typing import Any

from app.services.indicators import calculate_rsi
from app.domain.strategy.types import StrategySignal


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


def _round_rr_levels(action: str, stop_loss: float, take_profit: float) -> tuple[float, float]:
    """Round levels so rounding never lowers the reward-to-risk ratio.

    A BUY stop rounds up toward the entry and its target rounds up away from
    the entry. A SELL level rounds down. The 2R signal then stays at 2.0 or
    more after rounding, and the strict engine gate can accept it.
    """
    factor = 100000.0
    if action == "BUY":
        return (
            math.ceil(stop_loss * factor) / factor,
            math.ceil(take_profit * factor) / factor,
        )
    return (
        math.floor(stop_loss * factor) / factor,
        math.floor(take_profit * factor) / factor,
    )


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

    if action in {"BUY", "SELL"} and stop_loss is not None and take_profit is not None:
        stop_loss, take_profit = _round_rr_levels(action, stop_loss, take_profit)
    return StrategySignal(
        name=name,
        action=action,
        confidence=round(confidence, 4),
        entry_price=round(price, 5),
        stop_loss=stop_loss,
        take_profit=take_profit,
        entry_rule=entry_rule,
        exit_rule=exit_rule,
    )


# Widest structural risk a setup may take, in ATR. Beyond this the stop is so far
# away that the trade risks too much for a 2R target.
MAX_STRUCTURE_RISK_ATR = 2.0


def _structure_is_valid(action: str, price: float, stop_level: float) -> bool:
    """True when the stop level is on the losing side of the entry.

    A break can run so far that the swing or pivot it came from is now behind
    the price. There is no structure to lean on then, so the module must stand
    aside instead of placing a stop on the winning side.
    """
    if action == "BUY":
        return stop_level < price
    if action == "SELL":
        return stop_level > price
    return False


def _structural_levels(
    action: str,
    price: float,
    stop_level: float,
    atr_abs: float,
    *,
    buffer_atr: float = 0.5,
    reward: float = 2.0,
) -> tuple[float, float]:
    """Stop beyond a structural level, target at ``reward`` times the risk.

    The buffer keeps the stop outside the level, where ordinary noise is. A
    minimum risk of a quarter ATR stops a level that sits on the price from
    producing a stop with no room.
    """
    buffer = buffer_atr * atr_abs
    if action == "BUY":
        stop_loss = stop_level - buffer
        risk = max(price - stop_loss, atr_abs * 0.25)
        return _round_rr_levels(action, stop_loss, price + reward * risk)
    stop_loss = stop_level + buffer
    risk = max(stop_loss - price, atr_abs * 0.25)
    return _round_rr_levels(action, stop_loss, price - reward * risk)


def _build_structural_signal(
    name: str,
    action: str,
    confidence: float,
    price: float,
    atr_pct: float,
    atr_abs: float,
    stop_level: float,
    entry_rule: str,
    exit_rule: str,
    *,
    max_risk_atr: float = MAX_STRUCTURE_RISK_ATR,
) -> StrategySignal:
    """A directional signal whose stop sits beyond a structural level.

    Both guards live here, so every strategy gets the same answer:

    - a level on the wrong side of the entry means the break already ran, and the
      stop would sit on the winning side;
    - a stop farther than ``max_risk_atr`` means the trade risks too much for a
      2R target.

    Either case returns HOLD with the reason, never a stop at a fixed distance.
    """
    if not _structure_is_valid(action, price, stop_level):
        return _build_signal(
            name,
            "HOLD",
            0.25,
            price,
            atr_pct,
            "The move has already run past its structural level; the stop would be on the winning side.",
            "Wait for an entry that is still close to its level.",
        )
    stop_loss, take_profit = _structural_levels(action, price, stop_level, atr_abs)
    risk_atr = abs(price - stop_loss) / atr_abs
    if risk_atr > max_risk_atr:
        return _build_signal(
            name,
            "HOLD",
            0.25,
            price,
            atr_pct,
            f"Structural stop is {risk_atr:.2f} ATR away, above the {max_risk_atr:.1f} ATR cap.",
            "Wait for a setup whose stop is closer than the risk cap.",
        )
    return StrategySignal(
        name=name,
        action=action,
        confidence=round(max(0.0, min(0.99, confidence)), 4),
        entry_price=round(price, 5),
        stop_loss=stop_loss,
        take_profit=take_profit,
        entry_rule=entry_rule,
        exit_rule=exit_rule,
    )


# Point 3 guard. A false break closes back inside the broken level within a
# few bars and must not be treated as a real break.
FALSE_BREAK_BARS = 5


def _false_break(closes: list[float], level: float, action: str, bars: int = FALSE_BREAK_BARS) -> bool:
    """True when a recent close beyond ``level`` was followed by a close back inside."""
    recent = closes[-bars - 1:]
    saw_break = False
    for close in recent:
        beyond = close > level if action == "BUY" else close < level
        inside = close <= level if action == "BUY" else close >= level
        if beyond:
            saw_break = True
        elif saw_break and inside:
            return True
    return False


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
        return _round_rr_levels(action, stop_loss, take_profit)

    if action == "BUY":
        stop_loss = price * (1 - max(atr_pct * 1.2, 0.0015))
        take_profit = price * (1 + max(atr_pct * 2.4, 0.0030))
    else:
        stop_loss = price * (1 + max(atr_pct * 1.2, 0.0015))
        take_profit = price * (1 - max(atr_pct * 2.4, 0.0030))
    return _round_rr_levels(action, stop_loss, take_profit)