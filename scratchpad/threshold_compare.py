"""Compare MIN_CONFIDENCE 0.45 / 0.50 / 0.55 on the 44-feature model."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
WARMUP = 60
N_WINDOWS = 4
HORIZON = 5
ATR_THRESHOLD = 0.5
THRESHOLDS = (0.45, 0.50, 0.55)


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
times = [float(b[0]) for b in bars]
opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}
labels = {}
for i in idxs:
    if i + HORIZON < n and atr[i] > 0:
        f = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if f >= ATR_THRESHOLD else ("short" if f <= -ATR_THRESHOLD else "flat")
edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

preds = {}
window_of = {}
for w in range(N_WINDOWS):
    lo, hi = edges[w], edges[w + 1]
    test_set = [i for i in idxs if lo <= i < hi and i in labels]
    train_set = [i for i in idxs if i < lo and i in labels]
    if len(train_set) < 200:
        mid = lo + (hi - lo) // 2
        train_set = [i for i in idxs if lo <= i < mid and i in labels]
        test_set = [i for i in idxs if mid <= i < hi and i in labels]
    model = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
    model.fit(X[[pos[i] for i in train_set]], np.array([labels[i] for i in train_set]))
    proba = model.predict_proba(X[[pos[i] for i in test_set]])
    classes = [str(c) for c in model.classes_]
    li = classes.index("long") if "long" in classes else None
    si = classes.index("short") if "short" in classes else None
    for row, k in enumerate(test_set):
        preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                    float(proba[row][si]) if si is not None else 0.0)
        window_of[k] = w

for th in THRESHOLDS:
    print(f"\n=== threshold {th:.2f} ===")
    tot = [0, 0, 0, 0]
    for w in range(N_WINDOWS):
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if window_of[i] != w or max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            f = (closes[i + HORIZON] - closes[i]) / atr[i]
            ok = (f >= ATR_THRESHOLD) if d == "long" else (f <= -ATR_THRESHOLD)
            scored += 1; hits += int(ok); ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"  Win{w + 1}: long={ln} short={sn} signals={scored} accurate={hits} acc={acc:.1f}%")
        tot[0] += ln; tot[1] += sn; tot[2] += hits; tot[3] += scored
    acc = 100.0 * tot[2] / tot[3] if tot[3] else 0.0
    print(f"  TOTAL: long={tot[0]} short={tot[1]} signals={tot[3]} accurate={tot[2]} acc={acc:.2f}%")
