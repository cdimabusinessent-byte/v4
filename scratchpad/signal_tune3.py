"""Third pass: feature subsets, linear/MLP models, and volatility gating."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
WARMUP = 60
N_WINDOWS = 4


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n); tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(n); a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([float(b[0]) for b in bars])
opens = np.array([float(b[1]) for b in bars]); highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars]); closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars])
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens.tolist(), highs.tolist(), lows.tolist(), closes.tolist(), volumes.tolist(), times.tolist())
idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
Xfull = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}

labels = {}
target_long = {}
target_short = {}
atr_pct = {}
for i in idxs:
    if i + 5 < n and atr[i] > 0:
        fwd = (closes[i + 5] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= 0.5 else ("short" if fwd <= -0.5 else "flat")
        target_long[i] = fwd >= 0.5
        target_short[i] = fwd <= -0.5
    # causal ATR percentile from feature vector
    atr_pct[i] = matrix[i][FEATURE_NAMES.index("atr_pct100")]

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def walk(factory, cols):
    preds = {}
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi and i in labels]
        train_set = [i for i in idxs if i < lo and i in labels]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid and i in labels]
            test_set = [i for i in idxs if mid <= i < hi and i in labels]
        Xtr = Xfull[[pos[i] for i in train_set]][:, cols]
        ytr = np.array([labels[i] for i in train_set])
        Xte = Xfull[[pos[i] for i in test_set]][:, cols]
        model = factory()
        model.fit(Xtr, ytr)
        proba = model.predict_proba(Xte)
        classes = [str(c) for c in model.classes_]
        for row, i in enumerate(test_set):
            lp = float(proba[row][classes.index("long")]) if "long" in classes else 0.0
            sp = float(proba[row][classes.index("short")]) if "short" in classes else 0.0
            preds[i] = (lp, sp)
    return preds


def report(name, preds, thresholds=(0.40, 0.45, 0.50, 0.55)):
    print(f"\n=== {name} ===")
    for th in thresholds:
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if i not in target_long or max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            scored += 1
            hits += int(target_long[i] if d == "long" else target_short[i])
            if d == "long":
                ln += 1
            else:
                sn += 1
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"  th={th:.2f}: long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)


def rf_bal():
    return RandomForestClassifier(n_estimators=200, max_depth=8, min_samples_leaf=20,
                                  class_weight="balanced_subsample", random_state=42, n_jobs=-1)


def lr():
    return Pipeline([("sc", StandardScaler()), ("clf", LogisticRegression(max_iter=500, class_weight="balanced"))])


def mlp():
    return Pipeline([("sc", StandardScaler()), ("clf", MLPClassifier(hidden_layer_sizes=(32,), max_iter=60, random_state=42))])


all_cols = list(range(len(FEATURE_NAMES)))
no_onehot = [k for k, name in enumerate(FEATURE_NAMES) if not (name.startswith("hour_oh") or name.startswith("dow_oh"))]
no_time = [k for k, name in enumerate(FEATURE_NAMES) if name not in {
    "hour_num", "dow", "hour_sin", "hour_cos", "hour_sin2", "hour_cos2",
    "hour_sin3", "hour_cos3", "hour_sin4", "hour_cos4"} and not (name.startswith("hour_oh") or name.startswith("dow_oh"))]

for label, factory, cols in [
    ("RFbal full75", rf_bal, all_cols),
    ("RFbal no_onehot", rf_bal, no_onehot),
    ("RFbal no_time", rf_bal, no_time),
    ("LogReg full75", lr, all_cols),
    ("LogReg no_time", lr, no_time),
    ("MLP full75", mlp, all_cols),
]:
    print("training", label, flush=True)
    preds = walk(factory, cols)
    report(label, preds)
    if label == "RFbal full75":
        best_preds = preds

# Volatility gating on RF balanced full75 predictions.
print("\n=== RFbal full75 + ATR percentile gate (threshold 0.45) ===")
for pct_min in (0.0, 0.3, 0.5, 0.7, 0.8):
    ln = sn = hits = scored = 0
    for i, (lp, sp) in best_preds.items():
        if i not in target_long or max(lp, sp) < 0.45:
            continue
        if atr_pct.get(i, 0.0) < pct_min:
            continue
        d = "long" if lp >= sp else "short"
        scored += 1
        hits += int(target_long[i] if d == "long" else target_short[i])
        if d == "long":
            ln += 1
        else:
            sn += 1
    acc = 100.0 * hits / scored if scored else 0.0
    print(f"  atr_pct>={pct_min:.1f}: long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%")
