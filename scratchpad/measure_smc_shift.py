"""Measure an SMC structure-shift filter on the EURUSDz H1 bars.

Baseline SMC entries come from the current module (sweep, rejection,
displacement, structural stop guards). A structure-shift variant keeps only
entries where the displacement close also breaks the most recent prior
structure (swing high for BUY, swing low for SELL, or a K-bar extreme).
Forward return is the fixed 24-bar close-to-close change; cost is 8 bp.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.domain.strategy.modules.smart_money_concepts as smc
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

# The file holds 1,000-bar chunks, each ascending, stored newest chunk first.
# Sort by open time to get true chronological bars.
BARS = sorted(
    json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text()),
    key=lambda b: b[0],
)
H = 24
COST = 0.08
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]
WINDOW = 140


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


def classify(sig) -> str:
    if sig.action in ("BUY", "SELL"):
        return "entry"
    rule = sig.entry_rule
    if "No sweep" in rule:
        return "no_sweep"
    if "not a displacement bar" in rule:
        return "fail_displacement"
    if "structural level" in rule:
        return "wrong_side"
    if "ATR cap" in rule:
        return "risk_cap"
    return "other:" + rule[:40]


def recent_swing_high(highs, s, p, lookback=50):
    last_j = s - 1 - p
    first_j = max(p, last_j - lookback + 1)
    for j in range(last_j, first_j - 1, -1):
        if highs[j] == max(highs[j - p: j + p + 1]):
            return highs[j]
    return None


def recent_swing_low(lows, s, p, lookback=50):
    last_j = s - 1 - p
    first_j = max(p, last_j - lookback + 1)
    for j in range(last_j, first_j - 1, -1):
        if lows[j] == min(lows[j - p: j + p + 1]):
            return lows[j]
    return None


def main() -> None:
    module = smc.create_module()
    counts = Counter()
    entries = []
    t0 = time.time()
    for i in range(60, len(BARS)):
        sl = BARS[max(0, i - WINDOW + 1): i + 1]
        ctx = make_context(sl)
        sig = module.evaluate(ctx)
        kind = classify(sig)
        counts[kind] += 1
        if kind != "entry":
            continue
        if i + H >= len(BARS):
            continue
        entry_price = BARS[i][4]
        future_price = BARS[i + H][4]
        action = sig.action
        if action == "BUY":
            ret = (future_price / entry_price - 1.0) * 100.0
        else:
            ret = (entry_price - future_price) / entry_price * 100.0
        highs = ctx.highs
        lows = ctx.lows
        closes = ctx.closes
        s = len(closes) - 2  # sweep bar index inside the trimmed window
        row = {"i": i, "action": action, "net": ret - COST, "shift": {}}
        for p in (1, 2, 3):
            for lookback in (5, 10, 20, 50):
                if action == "BUY":
                    lvl = recent_swing_high(highs, s, p, lookback)
                    ok = lvl is not None and closes[-1] > lvl
                else:
                    lvl = recent_swing_low(lows, s, p, lookback)
                    ok = lvl is not None and closes[-1] < lvl
                row["shift"][f"swing_p{p}_lb{lookback}"] = ok
        for k in (2, 3, 4, 5, 10, 20):
            if action == "BUY":
                lvl = max(highs[s - k:s])
                row["shift"][f"break_k{k}"] = closes[-1] > lvl
            else:
                lvl = min(lows[s - k:s])
                row["shift"][f"break_k{k}"] = closes[-1] < lvl
        # Sweep-bar extreme and prior-bar extreme breaks.
        if action == "BUY":
            row["shift"]["sweep_bar"] = closes[-1] > highs[-2]
            row["shift"]["prior_bar"] = closes[-1] > highs[-3]
        else:
            row["shift"]["sweep_bar"] = closes[-1] < lows[-2]
            row["shift"]["prior_bar"] = closes[-1] < lows[-3]
        entries.append(row)
    print(f"baseline: {len(entries)} entries in {time.time()-t0:.1f}s")
    print("step counts:", dict(counts))

    def report(label, key):
        kept = [r for r in entries if r["shift"][key]]
        blocked = [r for r in entries if not r["shift"][key]]
        parts = []
        tot_n = 0
        tot_sum = 0.0
        for a, b, w in WINDOWS:
            rows = [r for r in kept if a <= r["i"] < b]
            n = len(rows)
            net = sum(r["net"] for r in rows) / n if n else 0.0
            parts.append(f"{w} {n} / {net:+.4f}%")
            tot_n += n
            tot_sum += sum(r["net"] for r in rows)
        tot_net = tot_sum / tot_n if tot_n else 0.0
        bavg = sum(r["net"] for r in blocked) / len(blocked) if blocked else 0.0
        print(f"{label}: " + " | ".join(parts) + f" | total {tot_n} / {tot_net:+.4f}% | blocked {len(blocked)} avg {bavg:+.4f}%")

    base_parts = []
    tot_n = 0
    tot_sum = 0.0
    for a, b, w in WINDOWS:
        rows = [r for r in entries if a <= r["i"] < b]
        n = len(rows)
        net = sum(r["net"] for r in rows) / n if n else 0.0
        base_parts.append(f"{w} {n} / {net:+.4f}%")
        tot_n += n
        tot_sum += sum(r["net"] for r in rows)
    print("baseline: " + " | ".join(base_parts) + f" | total {tot_n} / {tot_sum/tot_n if tot_n else 0:+.4f}%")

    keys = [k for k in entries[0]["shift"]] if entries else []
    for key in sorted(keys):
        report(key, key)
    print("entries:", len(entries), "buy:", sum(1 for r in entries if r["action"] == "BUY"),
          "sell:", sum(1 for r in entries if r["action"] == "SELL"))


if __name__ == "__main__":
    main()
