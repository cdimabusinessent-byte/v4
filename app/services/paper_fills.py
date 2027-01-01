"""Realistic paper fill simulation (TODO item 19).

These helpers are pure: they never touch the database or a broker client.
They model spread, adverse slippage, swap, and candle high/low exits for
long paper positions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Iterable


@dataclass(frozen=True)
class PaperFill:
    price: float
    spread_bps: float
    slippage_bps: float


def _non_negative(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


def paper_fill_price(mid_price: float, side: str, settings: Any) -> PaperFill:
    """Return a realistic fill price around the mid price.

    A market BUY pays the ask plus adverse slippage. A market SELL receives
    the bid minus adverse slippage. The spread is split evenly around mid.
    """
    mid = max(0.0, float(mid_price or 0.0))
    spread_bps = _non_negative(getattr(settings, "paper_spread_bps", 0.0), 0.0)
    slippage_bps = _non_negative(getattr(settings, "paper_slippage_bps", 0.0), 0.0)
    half_spread = spread_bps / 2.0 / 10_000.0
    slippage = slippage_bps / 10_000.0
    if str(side or "").strip().upper() == "BUY":
        price = mid * (1.0 + half_spread) * (1.0 + slippage)
    else:
        price = mid * (1.0 - half_spread) * (1.0 - slippage)
    return PaperFill(price=price, spread_bps=spread_bps, slippage_bps=slippage_bps)


def paper_swap(
    entry_time: datetime | None,
    exit_time: datetime | None,
    notional: float,
    settings: Any,
) -> float:
    """Return the signed swap cost for holding a paper position.

    The daily rate is a fraction of notional. A held position pays the swap,
    so the value is zero or negative.
    """
    rate = _non_negative(getattr(settings, "paper_swap_rate_daily", 0.0), 0.0)
    amount = max(0.0, float(notional or 0.0))
    if rate <= 0.0 or amount <= 0.0 or entry_time is None or exit_time is None:
        return 0.0
    start = entry_time if entry_time.tzinfo else entry_time.replace(tzinfo=UTC)
    end = exit_time if exit_time.tzinfo else exit_time.replace(tzinfo=UTC)
    days = max(0.0, (end - start).total_seconds() / 86_400.0)
    if days <= 0.0:
        return 0.0
    return -abs(amount * rate * days)


def _candle_time(candle: dict[str, Any]) -> int:
    try:
        return int(candle.get("time") or 0)
    except (TypeError, ValueError):
        return 0


def check_protective_exit(
    trade: Any,
    candles: Iterable[dict[str, Any]],
    *,
    entry_time: datetime | None = None,
) -> dict[str, Any] | None:
    """Check one long paper trade against candle high/low levels.

    A gap open through the stop fills at the open, not the stop. A gap open
    through the target fills at the open. If a candle touches both levels,
    the stop wins (the conservative assumption). Only candles at or after the
    entry time are checked.
    """
    stop = getattr(trade, "entry_stop_loss", None)
    target = getattr(trade, "entry_take_profit", None)
    try:
        stop_value = float(stop) if stop is not None else None
    except (TypeError, ValueError):
        stop_value = None
    try:
        target_value = float(target) if target is not None else None
    except (TypeError, ValueError):
        target_value = None
    if (stop_value is None or stop_value <= 0.0) and (target_value is None or target_value <= 0.0):
        return None
    started = entry_time or getattr(trade, "created_at", None)
    if started is not None and started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    entry_ts = int(started.timestamp()) if started is not None else None
    for candle in candles:
        if not isinstance(candle, dict):
            continue
        candle_ts = _candle_time(candle)
        if entry_ts is not None and candle_ts and candle_ts < entry_ts:
            continue
        try:
            open_price = float(candle.get("open") or 0.0)
            high = float(candle.get("high") or 0.0)
            low = float(candle.get("low") or 0.0)
        except (TypeError, ValueError):
            continue
        stop_hit = stop_value is not None and stop_value > 0.0 and low > 0.0 and low <= stop_value
        target_hit = (
            target_value is not None and target_value > 0.0 and high > 0.0 and high >= target_value
        )
        if stop_hit and target_hit:
            target_hit = False
        if stop_hit:
            gap = open_price > 0.0 and open_price <= stop_value
            return {
                "reason": "stop_loss",
                "price": open_price if gap else stop_value,
                "gap": bool(gap),
                "candle_time": candle_ts,
            }
        if target_hit:
            gap = open_price > 0.0 and open_price >= target_value
            return {
                "reason": "take_profit",
                "price": open_price if gap else target_value,
                "gap": bool(gap),
                "candle_time": candle_ts,
            }
    return None


def interval_seconds(interval: str) -> int:
    """Convert a candle interval label to seconds (default 1 hour)."""
    text = str(interval or "").strip().lower()
    if text.endswith("m"):
        try:
            return max(60, int(text[:-1]) * 60)
        except ValueError:
            return 3600
    if text.endswith("h"):
        try:
            return max(3600, int(text[:-1]) * 3600)
        except ValueError:
            return 3600
    if text.endswith("d"):
        try:
            return max(86_400, int(text[:-1]) * 86_400)
        except ValueError:
            return 86_400
    return 3600
