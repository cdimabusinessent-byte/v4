"""Reproduce the signal-quality baseline on fixed synthetic series.

Run from the repository root:

    .venv/bin/python tools/strategy_bench.py

The output is markdown so a run can be pasted into the audit document. Every
number comes from seeded data and a fixed procedure, so two runs agree. Compare
a change against these numbers before you commit it. See
``STRATEGY_TUNING_GUIDE.md`` for the procedure and the gates.

This harness measures signals; it does not measure profit. There is no fill
model and no real price series in the workspace.
"""

from __future__ import annotations

import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine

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
) -> dict[str, float]:
    """Evaluate every bar after the warm-up and return rates and counts."""
    engine = StrategyEngine(Settings())
    engine.MAX_CONTRIBUTOR_CORRELATION = correlation_limit
    actions: Counter[str] = Counter()
    correlation_blocks = 0
    worst_correlation: float | None = None
    for index in range(WARM_UP, len(data["closes"])):
        window = {key: values[: index + 1] for key, values in data.items()}
        decision = engine.evaluate(window, timeframe, spread_pct=spread_pct)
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


def main() -> None:
    print("# Strategy bench")
    print(f"\nBars per series: {BARS}, warm-up: {WARM_UP}, seeds are fixed.")
    signal_mix()
    independence()
    seed_spread()
    print("\nRegime gates are enforced by `tests/test_regime_classifier.py` (accuracy >= 80 %, flips <= 5 per 100 bars).")


if __name__ == "__main__":
    main()
