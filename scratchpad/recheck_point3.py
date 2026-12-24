"""Re-check the Point 3 false-break guard on correctly sorted EURUSDz H1 bars.

Compares each affected module with its false-break guard off and on.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.domain.strategy.modules.breakout as bo
import app.domain.strategy.modules.pivot_breakout as pb
import app.domain.strategy.modules.smart_money_concepts as smc
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

BARS = sorted(
    json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text()),
    key=lambda b: b[0],
)
H = 24
COST = 0.08
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]
WINDOW = 140


def context_for(sl):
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


def run(name, module):
    rows = []
    for i in range(60, len(BARS)):
        sl = BARS[max(0, i - WINDOW + 1): i + 1]
        ctx = context_for(sl)
        sig = module.evaluate(ctx)
        if sig.action not in ("BUY", "SELL") or i + H >= len(BARS):
            continue
        entry_price = BARS[i][4]
        future_price = BARS[i + H][4]
        ret = (future_price / entry_price - 1.0) if sig.action == "BUY" else (entry_price - future_price) / entry_price
        rows.append((i, ret * 100.0 - COST))
    return rows


def show(tag, rows):
    parts = []
    tot = 0.0
    for a, b, w in WINDOWS:
        sub = [r for r in rows if a <= r[0] < b]
        n = len(sub)
        net = sum(x[1] for x in sub) / n if n else 0.0
        parts.append(f"{w} {n} / {net:+.4f}%")
        tot += sum(x[1] for x in sub)
    print(f"{tag}: " + " | ".join(parts) + f" | total {len(rows)} / {tot/len(rows) if rows else 0:+.4f}%")


def main():
    fb_b = bo._false_break
    fb_p = pb._false_break
    try:
        bo._false_break = lambda *a, **k: False
        bo_off = run("breakout", bo.create_module())
        pb._false_break = lambda *a, **k: False
        pb_off = run("pivot", pb.create_module())
        bo._false_break = fb_b
        pb._false_break = fb_p
        bo_on = run("breakout", bo.create_module())
        pb_on = run("pivot", pb.create_module())
    finally:
        bo._false_break = fb_b
        pb._false_break = fb_p
    smc_rows = run("smc", smc.create_module())
    show("breakout guard off", bo_off)
    show("breakout guard on ", bo_on)
    show("pivot guard off", pb_off)
    show("pivot guard on ", pb_on)
    show("smc (no false-break guard)", smc_rows)
    for tag, off, on in (("breakout", bo_off, bo_on), ("pivot", pb_off, pb_on)):
        on_keys = {r[0] for r in on}
        blocked = [r for r in off if r[0] not in on_keys]
        if blocked:
            avg = sum(r[1] for r in blocked) / len(blocked)
            print(f"{tag} blocked by false-break: n={len(blocked)} avg net {avg:+.4f}%")


if __name__ == "__main__":
    main()
