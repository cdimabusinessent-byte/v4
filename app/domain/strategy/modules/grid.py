"""Grid: ATR-scaled bands around the fair value, with an entry trigger.

The old rule sold any print above the mean plus one step, which is why it voted
directionally on 70 of 220 random-walk bars. The new rule needs an ATR-scaled
band, a turn back toward the centre, a compressed volatility percentile, and a
1:2 reward-to-risk target at the centre.
"""

from __future__ import annotations

from statistics import mean, pstdev

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _round_rr_levels, _safe_rsi
from app.domain.strategy.types import StrategySignal

BAND_ATR = 1.0
# Compression gate (setup review Phase A item 1). On the three EURUSDz H1
# windows, keeping only entries with ATR percentile under 25 improved net
# expectancy from -0.0416 % to -0.0267 % over 1,064 trades.
MAX_COMPRESSION_PERCENTILE = 25.0


def _volatility_percentile(highs: list[float], lows: list[float], closes: list[float]) -> float:
    history = [
        _atr_pct(highs[: index + 1], lows[: index + 1], closes[: index + 1])
        for index in range(max(14, len(closes) - 60), len(closes))
    ]
    if not history:
        return 50.0
    current = history[-1]
    return 100.0 * sum(1 for value in history if value <= current) / len(history)


def create_module(parameters: dict[str, float] | None = None) -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        atr_pct = context.atr_pct
        price = closes[-1]
        atr_abs = max(atr_pct * price, price * 1e-9)

        center = mean(closes[-30:])
        deviation = pstdev(closes[-30:]) if len(closes) >= 30 else 0.0
        volatility_pct = _volatility_percentile(context.highs, context.lows, closes)

        if volatility_pct >= MAX_COMPRESSION_PERCENTILE:
            return _build_signal(
                "grid",
                "HOLD",
                0.2,
                price,
                atr_pct,
                f"Volatility percentile {volatility_pct:.0f} is not compressed; grid entries need a quiet market.",
                "Wait for a compressed market.",
            )

        band = BAND_ATR * atr_abs
        if price <= center - band:
            side = "BUY"
            turn = closes[-1] > closes[-2]
            rsi = _safe_rsi(closes, 14)
            confirmed = turn and rsi < 45
        elif price >= center + band:
            side = "SELL"
            turn = closes[-1] < closes[-2]
            rsi = _safe_rsi(closes, 14)
            confirmed = turn and rsi > 55
        else:
            distance = abs(price - center) / atr_abs
            return _build_signal(
                "grid",
                "HOLD",
                0.22,
                price,
                atr_pct,
                f"Price is {distance:.2f} ATR from the 30-bar centre; inside the band.",
                "Wait for price to leave the ATR band.",
            )

        if not confirmed:
            return _build_signal(
                "grid",
                "HOLD",
                0.25,
                price,
                atr_pct,
                f"Price is beyond the band ({side}) but has no turn-back trigger or RSI confirmation.",
                "Enter only on a turn back toward the centre.",
            )

        z_like = abs(price - center) / max(deviation, 1e-9)
        confidence = 0.45 + (0.15 * min(1.0, z_like / 2.0))

        # Target the centre and cap the stop at half that distance so the
        # signal holds 1:2 reward-to-risk. Round away from the entry so the
        # rounded levels never drop below 2R.
        reward_distance = max(abs(center - price), price * 1e-9)
        risk_distance = reward_distance / 2.0
        if side == "BUY":
            stop_loss, take_profit = _round_rr_levels(side, price - risk_distance, center)
        else:
            stop_loss, take_profit = _round_rr_levels(side, price + risk_distance, center)

        return StrategySignal(
            name="grid",
            action=side,
            confidence=round(min(0.8, confidence), 4),
            entry_price=round(price, 5),
            stop_loss=stop_loss,
            take_profit=take_profit,
            entry_rule=f"{side} at {z_like:.2f} sigma with a turn back toward the 30-bar centre.",
            exit_rule="Target the centre; stop at half the distance to the centre (1:2 reward-to-risk).",
        )

    return CallableStrategyModule("grid", evaluate)
