"""Signal engine on 3+ year live MT5 EURUSDz H1 bars.

Reports signal counts (long/short/flat) and accuracy per walk-forward window
with the validated 5-bar horizon and 0.5 ATR threshold. No trades.
"""

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix
from app.domain.strategy.signal_engine import (
    MIN_CONFIDENCE,
    SignalCandles,
    SignalEngine,
    load_signal_scorer,
)

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
MODEL = ROOT / "artifacts" / "signal_model.pkl"
HORIZON = 5
ATR_THRESHOLD = 0.5
WARMUP = 60
N_WINDOWS = 4


def atr_series(highs, lows, closes, period=14):
    n = len(closes)
    tr = [0.0] * n
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    out = [0.0] * n
    out[period - 1] = sum(tr[:period]) / period
    for i in range(period, n):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def main():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = [float(b[0]) for b in bars]
    opens = [float(b[1]) for b in bars]
    highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]
    closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    n = len(closes)
    print(f"File: {DATA.name}, bars: {n}", flush=True)

    atr = atr_series(highs, lows, closes)
    matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    scorer = load_signal_scorer(MODEL)
    if scorer is None:
        print("Model failed to load:", MODEL)
        return

    dirs = {}
    for i in range(MIN_BARS - 1, n):
        feats = matrix[i]
        if feats is None:
            continue
        proba = scorer(dict(zip(FEATURE_NAMES, feats)))
        long_p = float(proba.get("long", 0.0))
        short_p = float(proba.get("short", 0.0))
        direction = "long" if long_p >= short_p else "short"
        confidence = max(long_p, short_p)
        if confidence < MIN_CONFIDENCE:
            dirs[i] = "flat"
        else:
            dirs[i] = direction

    # Spot-check bulk scoring against SignalEngine.evaluate on a few bars.
    engine = SignalEngine(model_path=str(MODEL))
    spot_indices = [MIN_BARS - 1, 1000, 5000, 15000, 25000, n - 1]
    mismatches = 0
    for i in spot_indices:
        candles = SignalCandles(
            opens=opens[: i + 1],
            highs=highs[: i + 1],
            lows=lows[: i + 1],
            closes=closes[: i + 1],
            volumes=volumes[: i + 1],
            times=times[: i + 1],
        )
        actual = engine.evaluate(candles).direction
        if actual != dirs.get(i):
            mismatches += 1
            print(f"  MISMATCH at {i}: engine={actual} bulk={dirs.get(i)}")
    print(f"Spot-check vs SignalEngine.evaluate: {len(spot_indices) - mismatches}/{len(spot_indices)} match", flush=True)

    edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]
    print(f"Horizon={HORIZON} bars, threshold={ATR_THRESHOLD} ATR, min_confidence={MIN_CONFIDENCE}")
    print(f"Walk-forward windows: {N_WINDOWS}, warmup={WARMUP} bars")

    overall = {"long": 0, "short": 0, "flat": 0, "warmup": 0, "acc_hits": 0, "acc_n": 0}

    for k in range(N_WINDOWS):
        lo, hi = edges[k], edges[k + 1]
        long_n = short_n = flat_n = warmup_n = 0
        hits = scored = 0
        long_hits = long_scored = short_hits = short_scored = 0
        for i in range(lo, hi):
            d = dirs.get(i)
            if d is None:
                warmup_n += 1
                continue
            if d == "long":
                long_n += 1
            elif d == "short":
                short_n += 1
            else:
                flat_n += 1
            if d in ("long", "short") and i + HORIZON < n and atr[i] > 0:
                scored += 1
                fwd = closes[i + HORIZON] - closes[i]
                thr = ATR_THRESHOLD * atr[i]
                ok = (d == "long" and fwd >= thr) or (d == "short" and fwd <= -thr)
                if ok:
                    hits += 1
                if d == "long":
                    long_scored += 1
                    long_hits += int(ok)
                else:
                    short_scored += 1
                    short_hits += int(ok)
        acc = 100.0 * hits / scored if scored else 0.0
        long_acc = 100.0 * long_hits / long_scored if long_scored else 0.0
        short_acc = 100.0 * short_hits / short_scored if short_scored else 0.0
        print(
            f"Win{k + 1} bars {lo}-{hi}: long={long_n} short={short_n} flat={flat_n} "
            f"warmup={warmup_n} | directional={long_n + short_n} scored={scored} "
            f"accurate={hits} accuracy={acc:.1f}% "
            f"(long {long_acc:.1f}% n={long_scored}, short {short_acc:.1f}% n={short_scored})",
            flush=True,
        )
        overall["long"] += long_n
        overall["short"] += short_n
        overall["flat"] += flat_n
        overall["warmup"] += warmup_n
        overall["acc_hits"] += hits
        overall["acc_n"] += scored

    # Overall counts cover all bars, including the 60 bars before Win1
    # (walk-forward windows start at WARMUP=60, per learned_model_v3.py).
    total_long = sum(1 for d in dirs.values() if d == "long")
    total_short = sum(1 for d in dirs.values() if d == "short")
    total_flat = sum(1 for d in dirs.values() if d == "flat")
    total_warmup = n - total_long - total_short - total_flat
    total_acc = 100.0 * overall["acc_hits"] / overall["acc_n"] if overall["acc_n"] else 0.0
    print(
        f"TOTAL: long={total_long} short={total_short} flat={total_flat} "
        f"warmup={total_warmup} (pre-window bars 0-59: {60}) | "
        f"directional_scored={overall['acc_n']} "
        f"accurate={overall['acc_hits']} accuracy={total_acc:.1f}%"
    )

    last1000 = range(n - 1000, n)
    l1000 = {"long": 0, "short": 0, "flat": 0, "warmup": 0}
    for i in last1000:
        d = dirs.get(i)
        if d is None:
            l1000["warmup"] += 1
        else:
            l1000[d] += 1
    print(
        f"Last 1000 bars: long={l1000['long']} short={l1000['short']} "
        f"flat={l1000['flat']} warmup={l1000['warmup']}"
    )


if __name__ == "__main__":
    main()
