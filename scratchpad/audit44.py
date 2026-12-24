"""Audit the 44 signal-engine features and test stronger candidates/targets."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scratchpad"))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix
from lux_experiment import atr_series

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
WARMUP = 60
N_WINDOWS = 4


def ema_full(v, p):
    out = np.zeros(len(v)); out[0] = v[0]; a = 2.0 / (p + 1)
    for i in range(1, len(v)):
        out[i] = v[i] * a + out[i - 1] * (1 - a)
    return out


def extra_features(times, opens, highs, lows, closes, volumes, atr):
    n = len(closes)
    ema100 = ema_full(closes, 100)
    # rolling volume mean/std over 100
    vmean = np.zeros(n); vstd = np.zeros(n)
    cs = np.concatenate([[0.0], np.cumsum(volumes)])
    cs2 = np.concatenate([[0.0], np.cumsum(volumes * volumes)])
    for i in range(n):
        lo = max(0, i - 99); cnt = i - lo + 1
        m = (cs[i + 1] - cs[lo]) / cnt
        var = max(0.0, (cs2[i + 1] - cs2[lo]) / cnt - m * m)
        vmean[i] = m; vstd[i] = var ** 0.5
    # rolling 20 std for Bollinger position
    csum = np.concatenate([[0.0], np.cumsum(closes)])
    csum2 = np.concatenate([[0.0], np.cumsum(closes * closes)])
    bbpos = np.zeros(n)
    for i in range(19, n):
        m = (csum[i + 1] - csum[i - 19]) / 20
        var = max(0.0, (csum2[i + 1] - csum2[i - 19]) / 20 - m * m)
        sd = var ** 0.5
        bbpos[i] = (closes[i] - (m - 2 * sd)) / (4 * sd + 1e-12)
    day_open = np.zeros(n); last_day = -1; od = closes[0]
    for i in range(n):
        d = int(times[i] // 86400)
        if d != last_day:
            last_day = d; od = opens[i]
        day_open[i] = od
    out = {
        "ret10": [(closes[i] - closes[i - 10]) / atr[i] for i in range(n)],
        "ret20": [(closes[i] - closes[i - 20]) / atr[i] for i in range(n)],
        "ret60": [(closes[i] - closes[i - 60]) / atr[i] for i in range(n)],
        "ema100_dist": [(closes[i] - ema100[i]) / atr[i] for i in range(n)],
        "ema100_slope10": [(ema100[i] - ema100[i - 10]) / atr[i] for i in range(n)],
        "bb_pos": list(bbpos),
        "body_signed": [((closes[i] - opens[i]) / (highs[i] - lows[i] + 1e-12)) for i in range(n)],
        "range_atr": [(highs[i] - lows[i]) / atr[i] for i in range(n)],
        "gap_atr": [((opens[i] - (closes[i - 1] if i else closes[0])) / atr[i]) for i in range(n)],
        "wick_asym": [(((highs[i] - max(opens[i], closes[i])) - (min(opens[i], closes[i]) - lows[i])) / atr[i]) for i in range(n)],
        "vol_z100": [(volumes[i] - vmean[i]) / (vstd[i] + 1e-9) for i in range(n)],
        "day_open_dist": [(closes[i] - day_open[i]) / atr[i] for i in range(n)],
    }
    return out


payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([float(b[0]) for b in bars])
opens = np.array([float(b[1]) for b in bars]); highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars]); closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars])
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
names = list(FEATURE_NAMES)
idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}

print("Feature audit: 44 names, unique =", len(set(names)))
dup = [names[k] for k in range(len(names)) if names[k] == "range_pos50"]
# check duplicate column correlation
col_pos20 = names.index("price_pct20"); col_pos50 = names.index("range_pos50")
print("price_pct20 == range_pos50 for all rows:", bool(np.allclose(X[:, col_pos20], X[:, col_pos50])))

extras = extra_features(times, opens, highs, lows, closes, volumes, atr)
extra_names = list(extras.keys())
XE = np.array([[extras[k][i] for k in extra_names] for i in idxs], dtype=float)
print("extra candidate features:", extra_names)

# univariate signed 5-bar return correlation, direction match rate
fwd5 = np.array([(closes[i + 5] - closes[i]) / atr[i] if i + 5 < n else 0.0 for i in idxs])
print("\nTop 10 base features by |corr| with 5-bar return:")
cors = []
for k, name in enumerate(names):
    c = np.corrcoef(X[:, k], fwd5)[0, 1]
    cors.append((abs(c), c, name))
for _, c, name in sorted(cors, reverse=True)[:10]:
    print(f"  {name:24s} corr={c:+.4f}")
print("Weakest 10 base features by |corr|:")
for _, c, name in sorted(cors)[:10]:
    print(f"  {name:24s} corr={c:+.4f}")


def make_labels(H, T):
    labels = {}
    for i in idxs:
        if i + H < n:
            f = (closes[i + H] - closes[i]) / atr[i]
            labels[i] = "long" if f >= T else ("short" if f <= -T else "flat")
    return labels


edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def walkforward(cols, labels, H, T, thresholds, trees=150, base_X=None):
    Xuse = X if base_X is None else base_X
    preds = {}
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi and i in labels]
        train_set = [i for i in idxs if i < lo and i in labels]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid and i in labels]
            test_set = [i for i in idxs if mid <= i < hi and i in labels]
        model = RandomForestClassifier(n_estimators=trees, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
        model.fit(Xuse[[pos[i] for i in train_set]][:, cols], np.array([labels[i] for i in train_set]))
        proba = model.predict_proba(Xuse[[pos[i] for i in test_set]][:, cols])
        classes = [str(c) for c in model.classes_]
        li = classes.index("long") if "long" in classes else None
        si = classes.index("short") if "short" in classes else None
        for row, k in enumerate(test_set):
            preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                        float(proba[row][si]) if si is not None else 0.0)
    out = []
    for th in thresholds:
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            f = (closes[i + H] - closes[i]) / atr[i]
            ok = (f >= T) if d == "long" else (f <= -T)
            scored += 1; hits += int(ok)
            ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        out.append((th, ln, sn, scored, acc))
    return out


labels5 = make_labels(5, 0.5)
print("\n=== Base 44: high-confidence tail (walk-forward) ===")
for th, ln, sn, sc, acc in walkforward(list(range(44)), labels5, 5, 0.5, [0.45, 0.50, 0.55, 0.60, 0.65, 0.70]):
    print(f"  th={th:.2f} long={ln:5d} short={sn:5d} signals={sc:5d} acc={acc:5.1f}%", flush=True)

Xall = np.hstack([X, XE])
print("\n=== Base 44 vs Base 44 + 12 new candidate features ===")
for label, cols, mat in [
    ("base44", list(range(44)), X),
    ("base44+12new", list(range(44 + 12)), Xall),
    ("base43 (drop duplicate)", [k for k in range(44) if k != col_pos50], X),
]:
    for th, ln, sn, sc, acc in walkforward(cols, labels5, 5, 0.5, [0.45, 0.50, 0.55], trees=200, base_X=mat):
        print(f"  {label:24s} th={th:.2f} long={ln:5d} short={sn:5d} signals={sc:5d} acc={acc:5.1f}%", flush=True)

print("\n=== Alternative target definitions (RF walk-forward, threshold sweep) ===")
for H, T in [(5, 1.0), (10, 0.5), (10, 1.0), (20, 1.0), (20, 1.5), (20, 2.0)]:
    lab = make_labels(H, T)
    rows = walkforward(list(range(44)), lab, H, T, [0.40, 0.45, 0.50, 0.55, 0.60, 0.65], trees=150)
    valid = [r for r in rows if r[3] >= 150]
    best = max(valid, key=lambda r: r[4]) if valid else rows[-1]
    print(f"  H={H:2d} ATR={T:.1f}: best th={best[0]:.2f} signals={best[3]:5d} acc={best[4]:5.1f}% | " +
          " ".join(f"{r[0]:.2f}:{r[4]:.1f}%/{r[3]}" for r in rows), flush=True)
