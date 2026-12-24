"""Evaluate current signal-engine scoring settings on 3y live EURUSDz H1."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix
from app.domain.strategy.signal_engine import load_signal_scorer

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


def load_data():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = [float(b[0]) for b in bars]
    opens = [float(b[1]) for b in bars]
    highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]
    closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    return times, opens, highs, lows, closes, volumes


def main():
    times, opens, highs, lows, closes, volumes = load_data()
    n = len(closes)
    atr = atr_series(highs, lows, closes)
    matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    scorer = load_signal_scorer(MODEL)

    rows = []
    for i in range(MIN_BARS - 1, n):
        feats = matrix[i]
        if feats is None:
            continue
        proba = scorer(dict(zip(FEATURE_NAMES, feats)))
        lp = float(proba.get("long", 0.0))
        sp = float(proba.get("short", 0.0))
        rows.append((i, lp, sp))
    print("scored bars:", len(rows))

    # Probability statistics
    maxp = [max(lp, sp) for _, lp, sp in rows]
    pd = [max(lp, sp) / ((lp + sp) + 1e-9) for _, lp, sp in rows]
    for name, vals in (("max(long,short)", maxp), ("conditional max/(long+short)", pd)):
        s = sorted(vals)
        print(
            f"{name}: p50={s[len(s)//2]:.3f} p90={s[int(len(s)*0.9)]:.3f} "
            f"p95={s[int(len(s)*0.95)]:.3f} p99={s[int(len(s)*0.99)]:.3f} max={s[-1]:.3f}"
        )

    # Accuracy helper
    def is_acc(i, direction):
        if i + HORIZON >= n or atr[i] <= 0:
            return None
        fwd = closes[i + HORIZON] - closes[i]
        thr = ATR_THRESHOLD * atr[i]
        return (direction == "long" and fwd >= thr) or (direction == "short" and fwd <= -thr)

    def evaluate(label, select_fn):
        long_n = short_n = flat_n = 0
        hits = scored = 0
        for i, lp, sp in rows:
            d = select_fn(lp, sp)
            if d == "long":
                long_n += 1
            elif d == "short":
                short_n += 1
            else:
                flat_n += 1
            if d in ("long", "short"):
                ok = is_acc(i, d)
                if ok is not None:
                    scored += 1
                    hits += int(ok)
        acc = 100.0 * hits / scored if scored else 0.0
        print(
            f"{label:42s} long={long_n:5d} short={short_n:5d} flat={flat_n:5d} "
            f"scored={scored:5d} acc={acc:5.1f}%"
        )

    print("\n--- raw max(long,short) threshold ---")
    for th in (0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        def sel(lp, sp, th=th):
            m = max(lp, sp)
            if m < th:
                return "flat"
            return "long" if lp >= sp else "short"
        evaluate(f"raw th={th:.2f}", sel)

    print("\n--- conditional directional prob max/(long+short) threshold ---")
    for th in (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85):
        def sel(lp, sp, th=th):
            d = max(lp, sp) / ((lp + sp) + 1e-9)
            if d < th:
                return "flat"
            return "long" if lp >= sp else "short"
        evaluate(f"cond th={th:.2f}", sel)

    print("\n--- flat class probability is not exposed by scorer; raw long+short sum stats ---")
    sums = sorted(lp + sp for _, lp, sp in rows)
    print(f"long+short: p50={sums[len(sums)//2]:.3f} p90={sums[int(len(sums)*0.9)]:.3f} p99={sums[int(len(sums)*0.99)]:.3f}")


if __name__ == "__main__":
    main()
