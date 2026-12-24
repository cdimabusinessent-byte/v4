"""Measure grid signals by regime to settle the dead low-volatility eligibility.

For each grid entry on the EURUSDz H1 bars (after the compression gate), the
classifier state is computed on the full history up to that bar. The table
groups entries by current regime label and by the classifier volatility band.
Forward return is the fixed 24-bar close-to-close change; cost is 8 bp.
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.domain.strategy.modules.grid as gr
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct
from app.domain.strategy.regime import RegimeClassifier

BARS = sorted(
    json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text()),
    key=lambda b: b[0],
)
H = 24
COST = 0.08
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]


def _fast_grid_percentile(highs, lows, closes):
    n = len(closes)
    if n < 16:
        return 50.0
    tr = [0.0] * (n - 1)
    for j in range(1, n):
        tr[j - 1] = max(highs[j] - lows[j], abs(highs[j] - closes[j - 1]), abs(lows[j] - closes[j - 1]))
    start = max(14, n - 60)
    history = []
    for index in range(start, n):
        lo = max(0, index - 14)
        seg = tr[lo:index]
        atr = sum(seg) / len(seg) if seg else 0.0
        history.append(atr / max(closes[index], 1e-9))
    if not history:
        return 50.0
    current = history[-1]
    return 100.0 * sum(1 for v in history if v <= current) / len(history)


gr._volatility_percentile = _fast_grid_percentile


def make_context(sl):
    closes = [b[4] for b in sl]
    highs = [b[2] for b in sl]
    lows = [b[3] for b in sl]
    return StrategyContext(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=[b[5] for b in sl],
        timeframe="1h",
        atr_pct=_atr_pct(highs, lows, closes),
        price=closes[-1],
        opens=[b[1] for b in sl],
    )


def main() -> None:
    module = gr.create_module()
    classifier = RegimeClassifier()
    rows = []
    t0 = time.time()
    WINDOW = 140
    for i in range(60, len(BARS)):
        sl = BARS[max(0, i - WINDOW + 1): i + 1]
        ctx = make_context(sl)
        sig = module.evaluate(ctx)
        if sig.action not in ("BUY", "SELL"):
            continue
        if i + H >= len(BARS):
            continue
        entry_price = BARS[i][4]
        future_price = BARS[i + H][4]
        if sig.action == "BUY":
            ret = (future_price / entry_price - 1.0) * 100.0
        else:
            ret = (entry_price - future_price) / entry_price * 100.0
        hist = BARS[: i + 1]
        series = {
            "closes": [b[4] for b in hist],
            "highs": [b[2] for b in hist],
            "lows": [b[3] for b in hist],
            "volumes": [b[5] for b in hist],
        }
        state = classifier.classify(series)
        rows.append(
            {
                "i": i,
                "action": sig.action,
                "ret": ret,
                "net": ret - COST,
                "label": state.label,
                "vol": state.volatility,
                "adx": state.adx,
                "tstat_side": state.trend_side,
            }
        )
        if len(rows) % 100 == 0:
            print(f"progress {i} rows {len(rows)} elapsed {time.time()-t0:.0f}s", flush=True)
    print(f"total grid entries {len(rows)} in {time.time()-t0:.0f}s")

    def report(title, key_fn):
        print(f"\n{title}")
        print("| bucket | n | net % | W2 n / net | W1 n / net | W0 n / net |")
        print("|---|---|---|---|---|---|")
        buckets = defaultdict(list)
        for r in rows:
            buckets[key_fn(r)].append(r)
        for bucket in sorted(buckets):
            items = buckets[bucket]
            n = len(items)
            net = sum(x["net"] for x in items) / n
            parts = []
            for a, b, wname in WINDOWS:
                sub = [x for x in items if a <= x["i"] < b]
                sn = len(sub)
                snet = sum(x["net"] for x in sub) / sn if sn else 0.0
                parts.append(f"{sn} / {snet:+.4f}%")
            print(f"| {bucket} | {n} | {net:+.4f}% | " + " | ".join(parts) + " |")

    report("By current regime label", lambda r: r["label"])
    report("By classifier volatility band", lambda r: r["vol"])
    # Candidate: classifier emits low-volatility whenever volatility == "low".
    report(
        "By candidate label (volatility low -> low-volatility, else current label)",
        lambda r: "low-volatility" if r["vol"] == "low" else r["label"],
    )
    # Which grid entries are eligible today (range) vs blocked today?
    in_range = [r for r in rows if r["label"] == "range"]
    not_range = [r for r in rows if r["label"] != "range"]
    for name, items in (("eligible today (range)", in_range), ("not eligible today", not_range)):
        if items:
            n = len(items)
            net = sum(x["net"] for x in items) / n
            print(f"\n{name}: n={n} net={net:+.4f}%")
            low_vol = [x for x in items if x["vol"] == "low"]
            if low_vol:
                ln = len(low_vol)
                lnet = sum(x["net"] for x in low_vol) / ln
                print(f"  of which classifier volatility low: n={ln} net={lnet:+.4f}%")
    print("\nCounts by (label, volatility):")
    counts = defaultdict(int)
    for r in rows:
        counts[(r["label"], r["vol"])] += 1
    for key in sorted(counts):
        print(f"  {key}: {counts[key]}")


if __name__ == "__main__":
    main()
