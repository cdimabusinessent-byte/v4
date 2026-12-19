"""Reproduce the signal-quality baseline on fixed synthetic series.

Run from the repository root:

    .venv/bin/python tools/strategy_bench.py

The output is markdown so a run can be pasted into the audit document. Every
number comes from seeded data and a fixed procedure, so two runs agree. Compare
a change against these numbers before you commit it. See
``STRATEGY_TUNING_GUIDE.md`` for the procedure and the gates.

The last section replays recorded EURUSDz bars from ``data/recorded/`` when the
files exist. Each bar carries its broker spread in points, so the spread is the
recorded ask minus bid. This is real-series validation of the same run loop.

This harness measures signals; it does not measure profit. There is no fill
model. Flat and trend windows are picked from real bars by their return
t-statistic; they are not synthetic labels.
"""

from __future__ import annotations

import json
import math
import random
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, pstdev

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

WARM_UP = 60
BARS = 280
# Correlation limit above 1 means "off": every pair passes.
CORRELATION_OFF = 1.01

SERIES = (
    ("flat", 1, 0.0000),
    ("up-trend", 2, 0.0006),
    ("down-trend", 3, -0.0006),
    ("strong up-trend", 5, 0.0020),
    ("strong down-trend", 6, -0.0020),
)


def series(seed: int, drift: float, n: int = BARS, vol: float = 0.0012) -> dict[str, list[float]]:
    r = random.Random(seed)
    closes = [100.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1.0 + drift + r.gauss(0, vol)))
    highs = [c * (1 + abs(r.gauss(0, vol / 2))) for c in closes]
    lows = [c * (1 - abs(r.gauss(0, vol / 2))) for c in closes]
    opens = [closes[0]] + closes[:-1]
    volumes = [100.0 + r.random() * 40 for _ in closes]
    return {"opens": opens, "closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


def run(
    data: dict[str, list[float]],
    timeframe: str,
    spread_pct: float | None = None,
    correlation_limit: float = CORRELATION_OFF,
    spreads: list[float] | None = None,
) -> dict[str, float]:
    """Evaluate every bar after the warm-up and return rates and counts.

    ``spreads`` gives the spread as a fraction of price for each bar. When it
    is set, bar ``index - 1`` supplies the spread because ``evaluate`` drops the
    last (still-forming) row before it decides. ``spread_pct`` is the fixed
    fallback.
    """
    engine = StrategyEngine(Settings())
    engine.MAX_CONTRIBUTOR_CORRELATION = correlation_limit
    actions: Counter[str] = Counter()
    correlation_blocks = 0
    worst_correlation: float | None = None
    for index in range(WARM_UP, len(data["closes"])):
        window = {key: values[: index + 1] for key, values in data.items()}
        bar_spread = spreads[index - 1] if spreads is not None else spread_pct
        decision = engine.evaluate(window, timeframe, spread_pct=bar_spread)
        actions[decision.action] += 1
        if decision.block_reason and "counted twice" in decision.block_reason:
            correlation_blocks += 1
            value = (decision.independence or {}).get("max_abs_correlation")
            if value is not None:
                worst_correlation = value if worst_correlation is None else max(worst_correlation, value)
    total = sum(actions.values()) or 1
    return {
        "buy": actions["BUY"] / total,
        "sell": actions["SELL"] / total,
        "hold": actions["HOLD"] / total,
        "blocked": correlation_blocks,
        "worst_correlation": worst_correlation,
        "total": total,
    }


def section(title: str) -> None:
    print(f"\n## {title}\n")


def signal_mix() -> None:
    section("Signal mix (220 evaluations per cell, warm-up 60 bars)")
    print("| Series | 1d BUY / SELL | 1h BUY / SELL | 1m BUY / SELL | 1m at 1 bp spread |")
    print("|---|---|---|---|---|")
    for label, seed, drift in SERIES:
        data = series(seed, drift)
        day = run(data, "1d")
        hour = run(data, "1h")
        minute = run(data, "1m")
        minute_spread = run(data, "1m", spread_pct=0.0001)
        print(
            f"| {label} | {day['buy']:.1%} / {day['sell']:.1%} "
            f"| {hour['buy']:.1%} / {hour['sell']:.1%} "
            f"| {minute['buy']:.1%} / {minute['sell']:.1%} "
            f"| {minute_spread['buy']:.1%} / {minute_spread['sell']:.1%} |"
        )


def independence() -> None:
    section("Contributor independence (limit 0.5 on / 1.01 off)")
    print("| Series | tf | BUY / SELL off | BUY / SELL on | blocked | max abs corr |")
    print("|---|---|---|---|---|---|")
    for timeframe in ("1h", "1m"):
        for label, seed, drift in SERIES:
            data = series(seed, drift)
            off = run(data, timeframe, correlation_limit=CORRELATION_OFF)
            on = run(data, timeframe, correlation_limit=0.5)
            worst = on["worst_correlation"]
            print(
                f"| {label} | {timeframe} | {off['buy']:.1%} / {off['sell']:.1%} "
                f"| {on['buy']:.1%} / {on['sell']:.1%} | {on['blocked']} "
                f"| {worst if worst is not None else '-'} |"
            )


def seed_spread() -> None:
    section("Ten seeds of the strong 1m up-trend (drift 0.20 % per bar)")
    entries_off = entries_on = blocked = 0
    for seed in range(5, 15):
        data = series(seed, 0.0020)
        off = run(data, "1m", correlation_limit=CORRELATION_OFF)
        on = run(data, "1m", correlation_limit=0.5)
        entries_off += round(off["buy"] * off["total"])
        entries_on += round(on["buy"] * on["total"])
        blocked += on["blocked"]
    print(f"- entries off: **{entries_off}**")
    print(f"- entries on: **{entries_on}**")
    print(f"- blocked by correlation: **{blocked}**")


STRUCTURE_STRATEGIES = ("smart-money-concepts", "pivot-breakout", "sentiment-bias")


def context_at(data: dict[str, list[float]], index: int) -> StrategyContext:
    closes = data["closes"][: index + 1]
    highs = data["highs"][: index + 1]
    lows = data["lows"][: index + 1]
    return StrategyContext(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=data["volumes"][: index + 1],
        timeframe="1h",
        atr_pct=_atr_pct(highs, lows, closes),
        price=closes[-1],
        opens=data["opens"][: index + 1],
    )


def old_stop_distance_atr(atr_pct: float) -> float:
    """Distance of the fixed stop from ``_build_signal``, in ATR."""
    return max(atr_pct, 0.0015) / max(atr_pct, 1e-12)


def structure_stops() -> None:
    section("Structure stops (directional votes on the 1h bench series)")
    print("| Strategy | votes | old stop (ATR) | new stop median (ATR) | new stop range (ATR) | median risk (bp) |")
    print("|---|---:|---:|---:|---:|---:|")
    settings = Settings(news_sentiment_bias="0.6")
    for name in STRUCTURE_STRATEGIES:
        engine = StrategyEngine(settings)
        module = engine._strategy_modules[name]
        old_distances: list[float] = []
        new_distances: list[float] = []
        risks: list[float] = []
        datasets = [series(seed, drift) for _label, seed, drift in SERIES]
        for data in datasets:
            for index in range(60, len(data["closes"])):
                context = context_at(data, index)
                signal = module.evaluate(context)
                if signal.action not in {"BUY", "SELL"}:
                    continue
                atr_abs = max(context.atr_pct * context.price, 1e-12)
                old_distances.append(old_stop_distance_atr(context.atr_pct))
                new_distances.append(abs(signal.entry_price - signal.stop_loss) / atr_abs)
                risks.append(abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 10000.0)
        if not new_distances:
            print(f"| {name} | 0 | - | - | - | - |  # no trigger on this sample; see tests")
            continue
        print(
            f"| {name} | {len(new_distances)} | {median(old_distances):.2f} "
            f"| {median(new_distances):.2f} "
            f"| {min(new_distances):.2f}-{max(new_distances):.2f} "
            f"| {median(risks):.1f} |"
        )


REAL_DIR = ROOT / "data" / "recorded"
REAL_WINDOW = 160
REAL_PER_GROUP = 2
REAL_TIMEFRAMES = ("1d", "4h", "1h", "15m", "5m", "1m")


def load_recorded(path: Path) -> tuple[dict[str, object], dict[str, list[float]], list[float]]:
    payload = json.loads(path.read_text())
    point = float(payload["point"])
    bars = payload["bars"]
    data = {
        "opens": [float(bar[1]) for bar in bars],
        "highs": [float(bar[2]) for bar in bars],
        "lows": [float(bar[3]) for bar in bars],
        "closes": [float(bar[4]) for bar in bars],
        "volumes": [float(bar[5]) for bar in bars],
    }
    spreads = [
        float(bar[6]) * point / float(bar[4]) if float(bar[4]) > 0 else 0.0
        for bar in bars
    ]
    return payload, data, spreads


def trend_tstat(closes: list[float]) -> float:
    returns = [
        math.log(closes[i + 1] / closes[i])
        for i in range(len(closes) - 1)
        if closes[i] > 0 and closes[i + 1] > 0
    ]
    if len(returns) < 2:
        return 0.0
    mean_return = sum(returns) / len(returns)
    spread = pstdev(returns)
    return mean_return / spread * math.sqrt(len(returns)) if spread > 0 else 0.0


def real_windows(data: dict[str, list[float]]) -> tuple[list[int], list[int], list[int]]:
    count = len(data["closes"])
    scored = [
        (trend_tstat(data["closes"][start:start + REAL_WINDOW]), start)
        for start in range(0, count - REAL_WINDOW + 1, REAL_WINDOW)
    ]
    flats = [start for _t, start in sorted(scored, key=lambda item: abs(item[0]))[:REAL_PER_GROUP]]
    ups = [start for _t, start in sorted(scored, key=lambda item: -item[0])[:REAL_PER_GROUP]]
    downs = [start for _t, start in sorted(scored, key=lambda item: item[0])[:REAL_PER_GROUP]]
    return flats, ups, downs


def real_series() -> None:
    section("Real recorded EURUSDz series (bid OHLC + recorded spread per bar)")
    files = [REAL_DIR / f"eurusdz_{timeframe}.json" for timeframe in REAL_TIMEFRAMES]
    files = [path for path in files if path.exists()]
    if not files:
        print("No recorded files in `data/recorded/`; synthetic tables only.")
        return
    print(f"Windows: {REAL_WINDOW} bars, warm-up {WARM_UP}, {REAL_PER_GROUP} windows per group (flat = smallest |t|, trend = largest |t|).")
    print()
    print("| tf | bars | first bar (UTC) | spread > 0 | median nonzero spread |")
    print("|---|---:|---|---:|---:|")
    loaded = []
    for path in files:
        payload, data, spreads = load_recorded(path)
        bars = payload["bars"]
        nonzero = [value for value in spreads if value > 0]
        median_bp = median(nonzero) * 10000.0 if nonzero else 0.0
        first_day = datetime.fromtimestamp(int(bars[0][0]), timezone.utc).strftime("%Y-%m-%d")
        last_day = datetime.fromtimestamp(int(bars[-1][0]), timezone.utc).strftime("%Y-%m-%d")
        print(
            f"| {payload['timeframe']} | {len(bars)} | {first_day}..{last_day} | {len(nonzero)} "
            f"| {median_bp:.2f} bp |"
        )
        loaded.append((payload, data, spreads))
    print()
    print("| Window | tf | evals | BUY | SELL | entry rate |")
    print("|---|---|---:|---:|---:|---:|")
    for payload, data, spreads in loaded:
        timeframe = str(payload["timeframe"])
        flats, ups, downs = real_windows(data)
        for label, starts in (("real flat", flats), ("real up-trend", ups), ("real down-trend", downs)):
            buys = sells = total = 0
            for start in starts:
                window = {key: values[start:start + REAL_WINDOW] for key, values in data.items()}
                window_spreads = spreads[start:start + REAL_WINDOW]
                result = run(window, timeframe, spreads=window_spreads)
                buys += round(result["buy"] * result["total"])
                sells += round(result["sell"] * result["total"])
                total += result["total"]
            rate = (buys + sells) / total if total else 0.0
            print(f"| {label} | {timeframe} | {total} | {buys} | {sells} | {rate:.1%} |")


def main() -> None:
    print("# Strategy bench")
    print(f"\nBars per series: {BARS}, warm-up: {WARM_UP}, seeds are fixed.")
    signal_mix()
    structure_stops()
    independence()
    seed_spread()
    real_series()
    print("\nRegime gates are enforced by `tests/test_regime_classifier.py` (accuracy >= 80 %, flips <= 5 per 100 bars).")


if __name__ == "__main__":
    main()
