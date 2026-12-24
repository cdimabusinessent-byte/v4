"""Measure a compression gate for breakout and grid on the EURUSDz H1 bars.

Baseline signals from the current modules are bucketed by the volatility
percentile the module already computes. A gate keeps only signals under a
threshold. Forward return uses the fixed 24-bar close-to-close change; cost is
8 bp per trade. Windows are by entry bar: W2 oldest, W1 middle, W0 recent.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.domain.strategy.modules.breakout as bo
import app.domain.strategy.modules.grid as gr
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

BARS = sorted(
    json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text()),
    key=lambda b: b[0],
)
H = 24
COST = 0.08
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]


def _fast_breakout_percentile(highs, lows, closes):
    n = len(closes)
    if n < 16:
        return 50.0
    tr = [0.0] * (n - 1)
    for j in range(1, n):
        tr[j - 1] = max(highs[j] - lows[j], abs(highs[j] - closes[j - 1]), abs(lows[j] - closes[j - 1]))
    start = max(15, n - 60)
    history = []
    for index in range(start, n - 1):
        lo = max(0, index - 14)
        seg = tr[lo:index]
        atr = sum(seg) / len(seg) if seg else 0.0
        history.append(atr / max(closes[index], 1e-9))
    if not history:
        return 50.0
    current = history[-1]
    return 100.0 * sum(1 for v in history if v <= current) / len(history)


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


bo._volatility_percentile = _fast_breakout_percentile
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


WINDOW = 140


def collect(name: str, module, percentile_fn):
    # Every rule in these two modules reads at most the last ~90 bars.
    # A 140-bar window gives the same values and avoids O(n^2) work.
    signals = []
    for i in range(60, len(BARS)):
        sl = BARS[max(0, i - WINDOW + 1): i + 1]
        ctx = make_context(sl)
        sig = module.evaluate(ctx)
        if sig.action not in ("BUY", "SELL"):
            continue
        if i + H >= len(BARS):
            continue
        pct = percentile_fn(ctx.highs, ctx.lows, ctx.closes)
        entry_price = BARS[i][4]
        future_price = BARS[i + H][4]
        if sig.action == "BUY":
            ret = (future_price / entry_price - 1.0) * 100.0
        else:
            ret = (entry_price - future_price) / entry_price * 100.0
        row = {
            "i": i,
            "action": sig.action,
            "pct": pct,
            "ret": ret,
            "net": ret - COST,
        }
        if name == "breakout":
            highs = [b[2] for b in sl]
            lows = [b[3] for b in sl]
            level = max(highs[-41:-1]) if sig.action == "BUY" else min(lows[-41:-1])
            forward = [BARS[j][4] for j in range(i + 1, min(i + 6, len(BARS)))]
            if sig.action == "BUY":
                row["close_back_inside"] = any(c <= level for c in forward)
            else:
                row["close_back_inside"] = any(c >= level for c in forward)
        signals.append(row)
    return signals


def summarize(name: str, signals: list[dict], threshold: float | None) -> None:
    kept = [s for s in signals if threshold is None or s["pct"] < threshold]
    blocked = [s for s in signals if threshold is not None and s["pct"] >= threshold]
    parts = []
    total = [0, 0.0]
    for a, b, wname in WINDOWS:
        rows = [s for s in kept if a <= s["i"] < b]
        n = len(rows)
        net = sum(s["net"] for s in rows) / n if n else 0.0
        parts.append(f"{wname} {n} / {net:+.4f}%")
        total[0] += n
        total[1] += sum(s["net"] for s in rows)
    tot_n = total[0]
    tot_net = total[1] / tot_n if tot_n else 0.0
    line = f"{name} pct<{threshold if threshold is not None else 'off'}: " + " | ".join(parts)
    line += f" | total {tot_n} / {tot_net:+.4f}%"
    if blocked:
        bavg = sum(s["net"] for s in blocked) / len(blocked)
        line += f" | blocked {len(blocked)} avg {bavg:+.4f}%"
    print(line, flush=True)


def main() -> None:
    # Measure the pre-gate grid: open its compression gate for the baseline
    # collection, then bucket the recorded signals by percentile.
    original_grid_gate = gr.MAX_COMPRESSION_PERCENTILE
    try:
        for name, module, pfn in (
            ("breakout", bo.create_module(), _fast_breakout_percentile),
            ("grid", gr.create_module(), _fast_grid_percentile),
        ):
            if name == "grid":
                gr.MAX_COMPRESSION_PERCENTILE = 100.0
                module = gr.create_module()
            t0 = time.time()
            signals = collect(name, module, pfn)
            print(f"\n{name}: baseline signals {len(signals)} in {time.time()-t0:.1f}s", flush=True)
            pcts = sorted(s["pct"] for s in signals)
            if pcts:
                print(
                    f"  pct quartiles: min {pcts[0]:.0f} q1 {pcts[len(pcts)//4]:.0f} "
                    f"median {pcts[len(pcts)//2]:.0f} q3 {pcts[len(pcts)*3//4]:.0f} max {pcts[-1]:.0f}"
                )
            for threshold in (None, 50, 40, 30, 25):
                summarize(name, signals, threshold)
            if name == "breakout" and signals:
                low = [s for s in signals if s["pct"] < 25]
                high = [s for s in signals if s["pct"] >= 25]
                for label, rows in (("pct<25", low), ("pct>=25", high)):
                    if rows:
                        rate = sum(1 for s in rows if s.get("close_back_inside")) / len(rows)
                        print(f"  {label}: n={len(rows)} close-back-inside-5 rate {rate:.1%}")
    finally:
        gr.MAX_COMPRESSION_PERCENTILE = original_grid_gate


if __name__ == "__main__":
    main()
