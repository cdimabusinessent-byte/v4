from __future__ import annotations

from app.domain.strategy.modules.base import CallableStrategyModule, StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _ema
from app.services.strategy_engine import StrategySignal


def create_module() -> CallableStrategyModule:
    def evaluate(context: StrategyContext) -> StrategySignal:
        closes = context.closes
        highs = context.highs
        lows = context.lows
        volumes = context.volumes
        atr_pct = context.atr_pct

        """LuxAlgo-style confirmed pivot S/R breakout with EMA volume oscillator gate."""
        min_bars = 15 + 15 + 1
        if len(closes) < min_bars:
            return _build_signal(
                "pivot-breakout", "HOLD", 0.2, closes[-1], atr_pct,
                "Not enough bars for pivot confirmation.",
                "Wait for enough history.",
            )

        # --- volume oscillator (EMA5 vs EMA10 of tick volume, normalised) ---
        ema5 = _ema(volumes, 5)
        ema10 = _ema(volumes, 10)
        vol_osc = 100.0 * (ema5 - ema10) / max(ema10, 1e-9)

        # --- find most-recent confirmed pivot high and low ---
        # A pivot is confirmed only when right_bars candles have followed it.
        # We look at bar index -(right_bars+1) which is the last bar that has
        # right_bars confirmed bars after it.
        right_bars = 15
        left_bars = 15
        confirmed_end = len(highs) - right_bars  # exclusive upper bound
        confirmed_start = max(0, confirmed_end - 60)  # search window

        pivot_high: float | None = None
        pivot_low: float | None = None

        for i in range(confirmed_start, confirmed_end):
            if i < left_bars:
                continue
            window_high = highs[i - left_bars: i + right_bars + 1]
            window_low = lows[i - left_bars: i + right_bars + 1]
            if highs[i] == max(window_high):
                pivot_high = highs[i]
            if lows[i] == min(window_low):
                pivot_low = lows[i]

        if pivot_high is None or pivot_low is None:
            return _build_signal(
                "pivot-breakout", "HOLD", 0.2, closes[-1], atr_pct,
                "No confirmed pivots found in lookback window.",
                "Wait for pivot confirmation.",
            )

        price = closes[-1]
        last_high = highs[-1]
        last_low = lows[-1]
        last_open = closes[-2] if len(closes) >= 2 else price
        last_close = closes[-1]

        vol_thresh = 20.0
        volume_confirmed = vol_osc > vol_thresh

        if last_low < pivot_low and volume_confirmed:
            # Wick below support vs full candle break
            wick_down = last_open - last_close
            body_up = last_high - last_open
            if wick_down > 0 and body_up > wick_down:
                # Wick rejection — bullish reversal (BEAR_WICK_SUPPORT)
                action = "BUY"
                confidence = 0.70
            else:
                # Support fully broken — bearish continuation
                action = "SELL"
                confidence = 0.67
        elif last_high > pivot_high and volume_confirmed:
            # Wick above resistance vs full candle break
            wick_up = last_close - last_open
            body_down = last_open - last_low
            if wick_up < 0 and abs(body_down) > abs(wick_up):
                # Wick rejection — bearish reversal (BULL_WICK_RESISTANCE)
                action = "SELL"
                confidence = 0.70
            else:
                # Resistance fully broken — bullish continuation
                action = "BUY"
                confidence = 0.67
        else:
            action = "HOLD"
            confidence = 0.22

        return _build_signal(
            "pivot-breakout",
            action,
            confidence,
            price,
            atr_pct,
            "Entry on confirmed pivot S/R break with volume oscillator confirmation.",
            "Exit on failed breakout or SL/TP.",
        )

    return CallableStrategyModule("pivot-breakout", evaluate)