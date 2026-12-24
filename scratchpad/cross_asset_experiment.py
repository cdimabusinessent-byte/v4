"""Walk-forward test of causal cross-asset features (DXY, gold, US indices, oil)."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA_DIR = ROOT / "data" / "recorded"
EUR = DATA_DIR / "eurusdz_live_h1_3y.json"
ASSETS = {
    "DXY": DATA_DIR / "dxyz_h1_3y.json",
    "GOLD": DATA_DIR / "xauusdz_h1_3y.json",
    "SP500": DATA_DIR / "us500z_h1_3y.json",
    "NASDAQ": DATA_DIR / "ustecz_h1_3y.json",
    "OIL": DATA_DIR / "usoilz_h1_3y.json",
}
WARMUP = 60
N_WINDOWS = 4
HORIZON = 5
ATR_THRESHOLD = 0.5


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n); tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(n); a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


def ema(v, p):
    out = np.zeros(len(v)); out[0] = v[0]; k = 2.0 / (p + 1)
    for i in range(1, len(v)):
        out[i] = v[i] * k + out[i - 1] * (1 - k)
    return out


def load_bars(path):
    bars = json.loads(path.read_text())["bars"]
    times = np.array([float(b[0]) for b in bars])
    closes = np.array([float(b[4]) for b in bars])
    return times, closes


def align(asset_times, asset_closes, eur_times):
    idx = np.searchsorted(asset_times, eur_times, side="right") - 1
    if idx.min() < 0:
        raise ValueError("asset history starts after EURUSD history")
    aligned = asset_closes[idx]
    # Use change relative to previous distinct value only; for repeated values this is 0.
    return aligned


def asset_features(asset_path, eur_times):
    t, c = load_bars(asset_path)
    a = align(t, c, eur_times)
    n = len(a)
    e20 = ema(a, 20)
    f = {
        "ret1": np.zeros(n), "ret5": np.zeros(n), "ret20": np.zeros(n),
        "dist_ema20": ((a - e20) / (e20 + 1e-12)) * 100.0,
        "ema20_slope5": np.zeros(n),
    }
    for i in range(1, n):
        f["ret1"][i] = (a[i] / a[i - 1] - 1.0) * 100.0
    for i in range(5, n):
        f["ret5"][i] = (a[i] / a[i - 5] - 1.0) * 100.0
        f["ema20_slope5"][i] = (e20[i] / e20[i - 5] - 1.0) * 100.0
    for i in range(20, n):
        f["ret20"][i] = (a[i] / a[i - 20] - 1.0) * 100.0
    return f


payload = json.loads(EUR.read_text())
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
pos = {i: k for k, i in enumerate(idxs)}
Xbase = np.array([matrix[i] for i in idxs], dtype=float)

labels = {}
for i in idxs:
    if i + HORIZON < n and atr[i] > 0:
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
labeled = [i for i in idxs if i in labels]
edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

# Build cross-asset feature blocks.
cross = {}
for name, path in ASSETS.items():
    if not path.exists():
        print("missing", path)
        continue
    feats = asset_features(path, times)
    cross[name] = feats
    print(f"{name}: {len(feats)} features", flush=True)

all_cross_names = []
for name, feats in cross.items():
    for fname in feats:
        all_cross_names.append(f"{name.lower()}_{fname}")
all_cross = np.array([[cross[name][fname][i] for name, feats in cross.items() for fname in feats] for i in idxs], dtype=float)


def run(label, cols_extra, trees=300):
    if cols_extra:
        X = np.hstack([Xbase, all_cross[:, cols_extra]])
    else:
        X = Xbase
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
        model.fit(X[[pos[i] for i in train_set]], np.array([labels[i] for i in train_set]))
        proba = model.predict_proba(X[[pos[i] for i in test_set]])
        classes = [str(c) for c in model.classes_]
        li = classes.index("long") if "long" in classes else None
        si = classes.index("short") if "short" in classes else None
        for row, k in enumerate(test_set):
            preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                        float(proba[row][si]) if si is not None else 0.0)
    for th in (0.45, 0.50, 0.55):
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
            ok = (fwd >= ATR_THRESHOLD) if d == "long" else (fwd <= -ATR_THRESHOLD)
            scored += 1; hits += int(ok); ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"{label:24s} feats={X.shape[1]:2d} th={th:.2f} long={ln:5d} short={sn:5d} signals={scored:5d} accurate={hits:4d} acc={acc:5.2f}%", flush=True)


run("base44", [])
offset = 0
for name, feats in cross.items():
    k = len(feats)
    run(f"+{name}", list(range(offset, offset + k)))
    offset += k
run("+all cross", list(range(len(all_cross_names))))
