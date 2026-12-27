"""Save the strength snapshot and its anomalies for one refresh pass.

The news collectors store news. This module stores what the engine computes
from candles in the same pass: one ``currency_strength_snapshots`` row and the
new ``market_anomalies`` rows.

No network call and no broker session happens here. The caller passes a candle
reader. A read error is missing data and is reported, never filled with zero.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.intelligence import CurrencyStrengthSnapshot, MarketAnomaly

from .anomalies import anomaly_bucket, detect_anomalies
from .currency_strength import (
    DEFAULT_STRENGTH_SYMBOLS,
    CandleReader,
    candle_rows,
    log_return,
    solve_strength,
)

# H1 is the first strength release timeframe. The loop reads the matching
# 1-hour candles for the same pairs.
ANALYSIS_TIMEFRAME = "H1"
ANALYSIS_INTERVAL = "1h"
ANALYSIS_CANDLE_LIMIT = 100

# Limits so a slow or dead provider cannot block the refresh pass.
DEFAULT_PAIR_TIMEOUT_SECONDS = 4.0
DEFAULT_BUDGET_SECONDS = 45.0
# Stop reading after this many pairs in a row fail or time out. A dead
# terminal then costs a few pair timeouts, not the whole budget.
FAILURE_STREAK_LIMIT = 5


def mt5_in_market_data_path(settings: Any) -> bool:
    """True when a candle read can reach MT5 on this deployment."""
    provider = str(getattr(settings, "effective_market_data_provider", "auto") or "auto").lower()
    if provider == "mt5":
        return True
    if provider == "auto":
        priority = getattr(settings, "auto_market_data_priority", ()) or ()
        return any(str(item).lower() == "mt5" for item in priority)
    return False


def analysis_block_reason(settings: Any) -> str | None:
    """Why the analysis must not read candles, or ``None`` when it may.

    On deployment MT5 is the market data, so the analysis reads it through
    the normal market-data path. That path is safe for the web process:
    ``Mt5TradingClient`` holds one process lock around each session, and the
    analysis limits every read with a timeout, a time budget and a failure
    streak. An operator can still turn MT5 reads off with
    ``intelligence_analysis_allow_mt5``.
    """
    if not bool(getattr(settings, "intelligence_analysis_enabled", True)):
        return "analysis_disabled"
    if mt5_in_market_data_path(settings) and not bool(
        getattr(settings, "intelligence_analysis_allow_mt5", True)
    ):
        return "mt5_read_disabled"
    return None


def _parse_stamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def save_strength(
    db: Session,
    result: dict[str, Any],
    *,
    now: datetime | None = None,
) -> bool:
    """Store one strength result. Return True when a row was written.

    A result that is not available is not stored, so a page never shows an
    empty ranking as a real one. The same ``as_of`` and timeframe is stored
    once, so a repeated save of one pass adds no duplicate row.
    """
    if not result.get("available"):
        return False
    stamp = _parse_stamp(result.get("as_of")) or now or datetime.now(UTC)
    timeframe = str(result.get("timeframe") or ANALYSIS_TIMEFRAME)
    existing = db.scalar(
        select(CurrencyStrengthSnapshot.id).where(
            CurrencyStrengthSnapshot.as_of == stamp,
            CurrencyStrengthSnapshot.timeframe == timeframe,
        )
    )
    if existing is not None:
        return False
    db.add(
        CurrencyStrengthSnapshot(
            as_of=stamp,
            timeframe=timeframe,
            payload_json=json.dumps(result, default=str),
            created_at=now or datetime.now(UTC),
        )
    )
    db.commit()
    return True


def save_anomalies(
    db: Session,
    detections: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> int:
    """Store new anomaly rows. Return how many were added.

    The cooldown key ``(symbol, timeframe, kind, bucket)`` is unique, so a
    second detection in the same window is skipped instead of raising.
    """
    added = 0
    for item in detections:
        bucket = str(item.get("bucket") or "")
        symbol = str(item.get("symbol") or "")
        timeframe = str(item.get("timeframe") or ANALYSIS_TIMEFRAME)
        kind = str(item.get("kind") or "")
        if not bucket or not symbol or not kind:
            continue
        existing = db.scalar(
            select(MarketAnomaly.id).where(
                MarketAnomaly.symbol == symbol,
                MarketAnomaly.timeframe == timeframe,
                MarketAnomaly.kind == kind,
                MarketAnomaly.bucket == bucket,
            )
        )
        if existing is not None:
            continue
        detected_at = _parse_stamp(item.get("detected_at")) or now or datetime.now(UTC)
        expires_at = _parse_stamp(item.get("expires_at"))
        if expires_at is None:
            # An anomaly with no expiry is a bug. Skip it instead of storing it.
            continue
        db.add(
            MarketAnomaly(
                detected_at=detected_at,
                symbol=symbol[:40],
                timeframe=timeframe[:8],
                kind=kind[:40],
                severity=str(item.get("severity") or "low")[:20],
                confidence=float(item.get("confidence") or 0.0),
                measurements_json=json.dumps(item.get("measurements") or {}, default=str),
                bucket=bucket[:40],
                expires_at=expires_at,
            )
        )
        added += 1
    if added:
        db.commit()
    return added


async def collect_analysis(
    db: Session,
    read_candles: CandleReader,
    *,
    settings: Any = None,
    now: datetime | None = None,
    symbols: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Read candles once, save the strength snapshot and the anomalies.

    One bad pair never stops the pass. Each read has a timeout and the whole
    read has a time budget, so a slow provider cannot stall the loop. The
    returned summary says what was saved and which pairs failed, timed out or
    were skipped.
    """
    stamp = now or datetime.now(UTC)
    all_symbols = tuple(symbols or DEFAULT_STRENGTH_SYMBOLS)
    max_pairs = max(1, int(getattr(settings, "intelligence_analysis_max_pairs", len(all_symbols)) or len(all_symbols)))
    pair_symbols = all_symbols[:max_pairs]
    pair_timeout = max(0.1, float(getattr(settings, "intelligence_analysis_pair_timeout_seconds", DEFAULT_PAIR_TIMEOUT_SECONDS) or DEFAULT_PAIR_TIMEOUT_SECONDS))
    budget = max(0.1, float(getattr(settings, "intelligence_analysis_budget_seconds", DEFAULT_BUDGET_SECONDS) or DEFAULT_BUDGET_SECONDS))
    cooldown = max(1, int(getattr(settings, "intelligence_anomaly_cooldown_minutes", 30) or 30))
    returns: dict[str, float | None] = {}
    candles_by_symbol: dict[str, Any] = {}
    failed: list[str] = []
    timed_out: list[str] = []
    missing: list[str] = []
    skipped: list[str] = []
    stopped_early = False
    streak = 0
    started = monotonic()

    for position, symbol in enumerate(pair_symbols):
        remaining = budget - (monotonic() - started)
        if remaining <= 0:
            skipped = list(pair_symbols[position:])
            break
        try:
            candles = await asyncio.wait_for(
                read_candles(symbol, ANALYSIS_INTERVAL, ANALYSIS_CANDLE_LIMIT),
                timeout=min(pair_timeout, remaining),
            )
        except asyncio.TimeoutError:
            timed_out.append(symbol)
            returns[symbol] = None
            streak += 1
        except Exception:  # noqa: BLE001 - a read error is missing data
            failed.append(symbol)
            returns[symbol] = None
            streak += 1
        else:
            rows = candle_rows(candles)
            if not rows:
                # An empty series is missing data, not a provider failure.
                missing.append(symbol)
                returns[symbol] = None
                streak = 0
                continue
            candles_by_symbol[symbol] = rows
            returns[symbol] = log_return(rows)
            streak = 0
            continue
        if streak >= FAILURE_STREAK_LIMIT:
            # The provider is down. Do not spend the rest of the budget on it.
            skipped = list(pair_symbols[position + 1 :])
            stopped_early = True
            break

    strength = solve_strength(returns, timeframe=ANALYSIS_TIMEFRAME, as_of=stamp)
    strength["failed_pairs"] = failed
    strength_saved = save_strength(db, strength, now=stamp)

    detections: list[dict[str, Any]] = []
    bucket = anomaly_bucket(stamp, cooldown)
    for symbol, candles in candles_by_symbol.items():
        detections.extend(
            detect_anomalies(
                candles,
                symbol=symbol,
                timeframe=ANALYSIS_TIMEFRAME,
                detected_at=stamp,
                cooldown_minutes=cooldown,
            )
        )
    anomalies_saved = save_anomalies(db, detections, now=stamp)

    return {
        "available": bool(strength.get("available")),
        "reason": strength.get("reason"),
        "timeframe": ANALYSIS_TIMEFRAME,
        "pairs": len(pair_symbols),
        "pairs_read": len(candles_by_symbol),
        "failed_pairs": failed,
        "missing_pairs": missing,
        "timed_out_pairs": timed_out,
        "skipped_pairs": skipped,
        "budget_exceeded": bool(skipped) and not stopped_early,
        "stopped_early": stopped_early,
        "elapsed_seconds": round(monotonic() - started, 3),
        "strength_saved": strength_saved,
        "anomalies_found": len(detections),
        "anomalies_saved": anomalies_saved,
        "bucket": bucket,
    }


__all__ = [
    "ANALYSIS_CANDLE_LIMIT",
    "ANALYSIS_INTERVAL",
    "ANALYSIS_TIMEFRAME",
    "DEFAULT_BUDGET_SECONDS",
    "DEFAULT_PAIR_TIMEOUT_SECONDS",
    "FAILURE_STREAK_LIMIT",
    "analysis_block_reason",
    "mt5_in_market_data_path",
    "collect_analysis",
    "save_anomalies",
    "save_strength",
]
