"""Server-side chart overlays computed from market candles."""

import math


def detect_fvg_zones(candles: list[dict]) -> list[dict]:
    """Return unmitigated fair value gap zones for the given candles."""
    zones: list[dict] = []
    for i in range(2, len(candles)):
        first = candles[i - 2]
        last = candles[i]
        first_high = float(first["high"])
        first_low = float(first["low"])
        last_low = float(last["low"])
        last_high = float(last["high"])
        if first_high < last_low:
            top = last_low
            bottom = first_high
            mitigated = False
            for j in range(i + 1, len(candles)):
                candle = candles[j]
                if float(candle["low"]) <= top and float(candle["high"]) >= bottom:
                    mitigated = True
                    break
            if not mitigated:
                zones.append({"bull": True, "top": top, "bottom": bottom, "at": i - 2})
        if first_low > last_high:
            top = first_low
            bottom = last_high
            mitigated = False
            for j in range(i + 1, len(candles)):
                candle = candles[j]
                if float(candle["high"]) >= bottom and float(candle["low"]) <= top:
                    mitigated = True
                    break
            if not mitigated:
                zones.append({"bull": False, "top": top, "bottom": bottom, "at": i - 2})
    return zones[-20:]


def calculate_rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) <= period:
        raise ValueError(f"Need more than {period} prices to compute RSI.")

    gains: list[float] = []
    losses: list[float] = []
    for previous, current in zip(closes, closes[1:]):
        change = current - previous
        gains.append(max(change, 0.0))
        losses.append(abs(min(change, 0.0)))

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    for gain, loss in zip(gains[period:], losses[period:]):
        average_gain = ((average_gain * (period - 1)) + gain) / period
        average_loss = ((average_loss * (period - 1)) + loss) / period

    if average_loss == 0:
        return 100.0

    relative_strength = average_gain / average_loss
    return round(100 - (100 / (1 + relative_strength)), 2)


def chart_indicators(candles: list[dict], period: int = 14) -> dict:
    """Return chart toolbar indicators computed on the server."""
    closes: list[float] = []
    for item in candles:
        try:
            close = float(item["close"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(close):
            closes.append(close)
    if len(closes) <= period:
        return {"rsi": None}
    try:
        return {"rsi": calculate_rsi(closes, period=period)}
    except (ValueError, TypeError):
        return {"rsi": None}
