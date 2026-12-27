"""Relative currency strength from pair returns.

The input is a mapping of pair to candles, or a mapping of pair to a single
log return. The solver fits one strength value per currency with a small ridge
least-squares so a missing pair is reported, never filled with zero.

No network call and no broker session happens here. The caller passes candles
from the existing MT5 read path, or synthetic candles in a test.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable, Iterable, Sequence

CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD")

# The eight majors plus the main crosses. Symbols are the plain eight-currency
# names; a broker suffix is stripped before the split.
DEFAULT_STRENGTH_SYMBOLS: tuple[str, ...] = (
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "AUDUSD",
    "NZDUSD",
    "EURGBP",
    "EURJPY",
    "EURCHF",
    "EURCAD",
    "EURAUD",
    "EURNZD",
    "GBPJPY",
    "GBPCHF",
    "GBPCAD",
    "GBPAUD",
    "GBPNZD",
    "AUDJPY",
    "AUDCAD",
    "AUDCHF",
    "AUDNZD",
    "NZDJPY",
    "NZDCAD",
    "NZDCHF",
    "CADJPY",
    "CADCHF",
    "CHFJPY",
)

RIDGE = 0.01


def parse_pair(symbol: str) -> tuple[str, str] | None:
    """Split a symbol into base and quote, or return ``None``."""
    text = "".join(ch for ch in str(symbol).upper().strip() if ch.isalpha())
    for cut in (6,):
        if len(text) < cut:
            continue
        base, quote = text[:3], text[3:cut]
        if base in CURRENCIES and quote in CURRENCIES:
            return base, quote
    return None


def candle_rows(candles: Sequence[Any]) -> list[Any]:
    """Normalise candles to ``[time, open, high, low, close, volume]`` rows.

    ``TradingService.get_market_candles`` returns dicts. MT5 and the tests
    return sequences. Both are accepted, so one reader feeds every module.
    """
    rows: list[Any] = []
    for row in candles or ():
        if isinstance(row, Mapping):
            try:
                rows.append(
                    [
                        row.get("time"),
                        float(row["open"]),
                        float(row["high"]),
                        float(row["low"]),
                        float(row["close"]),
                        row.get("volume"),
                    ]
                )
            except (KeyError, TypeError, ValueError):
                continue
        else:
            rows.append(row)
    return rows


def closes_from_candles(candles: Sequence[Sequence[Any]]) -> list[float]:
    """Read close prices from ``[time, open, high, low, close, ...]`` rows."""
    closes: list[float] = []
    for row in candles or ():
        if len(row) < 5:
            continue
        try:
            closes.append(float(row[4]))
        except (TypeError, ValueError):
            continue
    return closes


def log_return(candles: Sequence[Sequence[Any]]) -> float | None:
    """Log return over the whole candle window. ``None`` when data is thin."""
    closes = closes_from_candles(candles)
    if len(closes) < 2:
        return None
    first, last = closes[0], closes[-1]
    if first <= 0 or last <= 0:
        return None
    return math.log(last / first)


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Solve a small dense system with partial pivoting."""
    size = len(vector)
    rows = [list(matrix[i]) + [vector[i]] for i in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(rows[row][column]))
        if abs(rows[pivot][column]) < 1e-12:
            return None
        rows[column], rows[pivot] = rows[pivot], rows[column]
        divisor = rows[column][column]
        rows[column] = [value / divisor for value in rows[column]]
        for row in range(size):
            if row == column:
                continue
            factor = rows[row][column]
            if factor == 0.0:
                continue
            rows[row] = [a - factor * b for a, b in zip(rows[row], rows[column])]
    return [rows[i][size] for i in range(size)]


def solve_strength(
    pair_returns: dict[str, float | None],
    *,
    timeframe: str = "H1",
    weights: dict[str, float] | None = None,
    momentum: dict[str, float | None] | None = None,
    previous: dict[str, float] | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Fit relative strength for the eight currencies.

    Returns ``currencies``, ``ranking``, ``supporting``, ``conflicting``,
    ``missing`` and ``confidence``. Unused pairs are listed in ``missing_pairs``.
    """
    present = [code for code in CURRENCIES]
    index = {code: position for position, code in enumerate(present)}
    rows: list[list[float]] = []
    targets: list[float] = []
    used_pairs: list[str] = []
    missing_pairs: list[str] = []

    for symbol in sorted(pair_returns):
        pair = parse_pair(symbol)
        value = pair_returns[symbol]
        if pair is None or value is None or not math.isfinite(float(value)):
            missing_pairs.append(symbol)
            continue
        base, quote = pair
        row = [0.0] * len(present)
        row[index[base]] = 1.0
        row[index[quote]] = -1.0
        weight = max(0.0, float((weights or {}).get(symbol, 1.0)))
        if weight <= 0:
            missing_pairs.append(symbol)
            continue
        rows.append([value * weight for value in row])
        targets.append(float(value) * weight)
        used_pairs.append(symbol)

    if not used_pairs:
        return {
            "as_of": (as_of or datetime.now(UTC)).isoformat(),
            "timeframe": timeframe,
            "available": False,
            "reason": "no_pair_returns",
            "currencies": {},
            "ranking": [],
            "supporting": [],
            "conflicting": [],
            "missing": list(CURRENCIES),
            "missing_pairs": missing_pairs,
            "confidence": 0.0,
            "used_pairs": [],
        }

    size = len(present)
    normal = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for row, target in zip(rows, targets):
        for i in range(size):
            if row[i] == 0.0:
                continue
            rhs[i] += row[i] * target
            for j in range(size):
                normal[i][j] += row[i] * row[j]
    for i in range(size):
        normal[i][i] += RIDGE
    solution = _solve(normal, rhs)
    if solution is None:
        return {
            "as_of": (as_of or datetime.now(UTC)).isoformat(),
            "timeframe": timeframe,
            "available": False,
            "reason": "unsolvable_system",
            "currencies": {},
            "ranking": [],
            "supporting": [],
            "conflicting": [],
            "missing": list(CURRENCIES),
            "missing_pairs": missing_pairs,
            "confidence": 0.0,
            "used_pairs": used_pairs,
        }

    # Centre the fit so the ranking compares currencies, not the market mean.
    mean = sum(solution) / size
    centred = [value - mean for value in solution]
    peak = max(abs(value) for value in centred) or 1.0
    scores = {code: round(centred[index[code]] / peak, 4) for code in present}

    residual = 0.0
    for row, target in zip(rows, targets):
        predicted = sum(row[i] * solution[i] for i in range(size))
        residual += (predicted - target) ** 2
    rmse = math.sqrt(residual / max(1, len(rows)))
    coverage = len({code for symbol in used_pairs for code in (parse_pair(symbol) or ("", "")) if code})
    confidence = round(max(0.0, min(1.0, 0.5 + 0.4 * (coverage / 8) - 4 * rmse)), 4)

    ranking = sorted(present, key=lambda code: scores[code], reverse=True)
    supporting: list[str] = []
    conflicting: list[str] = []
    for symbol in used_pairs:
        base, quote = parse_pair(symbol) or ("", "")
        expected = scores[base] - scores[quote]
        actual = float(pair_returns[symbol] or 0.0)
        if abs(expected) < 1e-9:
            continue
        (supporting if expected * actual > 0 else conflicting).append(symbol)

    currencies: dict[str, dict[str, Any]] = {}
    for rank, code in enumerate(ranking, start=1):
        change = None
        if previous and code in previous:
            change = round(scores[code] - float(previous[code]), 4)
        momentum_score = None
        if momentum and momentum.get(code) is not None:
            momentum_score = round(float(momentum[code]), 4)  # type: ignore[arg-type]
        currencies[code] = {
            "score": scores[code],
            "rank": rank,
            "change": change,
            "momentum": momentum_score,
            "confidence": confidence,
        }

    missing = [code for code in CURRENCIES if not any(code in (parse_pair(symbol) or ()) for symbol in used_pairs)]
    return {
        "as_of": (as_of or datetime.now(UTC)).isoformat(),
        "timeframe": timeframe,
        "available": True,
        "currencies": currencies,
        "ranking": ranking,
        "supporting": sorted(supporting),
        "conflicting": sorted(conflicting),
        "missing": missing,
        "missing_pairs": missing_pairs,
        "confidence": confidence,
        "used_pairs": used_pairs,
    }


CandleReader = Callable[[str, str, int], Awaitable[Sequence[Sequence[Any]]]]


async def collect_strength(
    read_candles: CandleReader,
    *,
    symbols: Iterable[str] = DEFAULT_STRENGTH_SYMBOLS,
    timeframe: str = "H1",
    interval: str = "1h",
    limit: int = 100,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Read candles for each pair and fit the strength.

    A pair that fails to read is reported as missing. One bad pair never stops
    the pass.
    """
    returns: dict[str, float | None] = {}
    failed: list[str] = []
    for symbol in symbols:
        try:
            candles = await read_candles(symbol, interval, limit)
        except Exception:  # noqa: BLE001 - a read error is missing data
            failed.append(symbol)
            returns[symbol] = None
            continue
        returns[symbol] = log_return(candle_rows(candles))
    result = solve_strength(returns, timeframe=timeframe, as_of=as_of)
    result["failed_pairs"] = failed
    return result


__all__ = [
    "CURRENCIES",
    "DEFAULT_STRENGTH_SYMBOLS",
    "candle_rows",
    "collect_strength",
    "closes_from_candles",
    "log_return",
    "parse_pair",
    "solve_strength",
]
