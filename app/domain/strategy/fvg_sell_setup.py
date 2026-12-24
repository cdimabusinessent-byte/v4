"""FVG sell setup detector.

A setup fires when:
- A 4H sell FVG (or non-tested sell FVG) exists that price never broke.
- A new 15m sell FVG forms inside or very near that 4H FVG.
- No major news is within the stand-aside window (block before news; allow after).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _fvg(candles: list[dict[str, Any]], i: int) -> tuple[float, float] | None:
    """Return (top, bottom) of a bearish FVG at index i, or None."""
    if i < 2:
        return None
    # bearish FVG: high[i-2] < low[i]  (gap between candle i-2 high and candle i low)
    if candles[i - 2]["high"] < candles[i]["low"]:
        return float(candles[i - 2]["high"]), float(candles[i]["low"])
    return None


def untested_4h_sell_fvgs(candles_4h: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Return 4H sell FVGs that price never broke back into."""
    out: list[tuple[float, float]] = []
    for i in range(2, len(candles_4h)):
        gap = _fvg(candles_4h, i)
        if gap is None:
            continue
        top, bottom = gap
        # check later candles never close inside the gap
        broken = False
        for c in candles_4h[i + 1 :]:
            if c["low"] <= top and c["high"] >= bottom:
                broken = True
                break
        if not broken:
            out.append((top, bottom))
    return out[-5:]


def new_15m_sell_fvg_near(candles_15m: list[dict[str, Any]], zone: tuple[float, float], tolerance: float = 0.001) -> bool:
    """True if the latest 15m candle forms a sell FVG inside or near zone."""
    if len(candles_15m) < 3:
        return False
    gap = _fvg(candles_15m, len(candles_15m) - 1)
    if gap is None:
        return False
    top, bottom = gap
    ztop, zbottom = zone
    lo = min(ztop, zbottom) - tolerance
    hi = max(ztop, zbottom) + tolerance
    return bottom >= lo and top <= hi


def news_blocks(now: datetime, news_events: list[Any]) -> bool:
    """Block if a major news event is within 60 minutes before now."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    for ev in news_events:
        et = getattr(ev, "event_time", None)
        if et is None:
            continue
        if et.tzinfo is None:
            et = et.replace(tzinfo=timezone.utc)
        delta_min = (et - now).total_seconds() / 60.0
        # block if event is within 60 min before now (not after)
        # Block only setups that are prior to a major news event.
        # Allow setups after the event has passed.
        if 0 <= delta_min <= 60:
            return True
    return False


def detect(candles_4h, candles_15m, now, news_events) -> bool:
    if news_blocks(now, news_events):
        return False
    for zone in untested_4h_sell_fvgs(candles_4h):
        if new_15m_sell_fvg_near(candles_15m, zone):
            return True
    return False
