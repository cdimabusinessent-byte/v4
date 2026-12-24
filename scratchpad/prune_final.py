"""Compare old75 vs pruned sets with the production RF (300 trees)."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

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
times = [float(b[0]) for b in bars]
opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
names = list(FEATURE_NAMES)
idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}
labels = {}
target_long = {}; target_short = {}
for i in idxs:
    if i + 5 < n and atr[i] > 0:
        fwd = (closes[i + 5] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= 0.5 else ("short" if fwd <= -0.5 else "flat")
        target_long[i] = fwd >= 0.5
        target_short[i] = fwd <= -0.5
labeled = [i for i in idxs if i in labels]
rf = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
rf.fit(np.array([X[pos[i]] for i in labeled]), np.array([labels[i] for i in labeled]))
imp = dict(zip(names, rf.feature_importances_))
top60 = [k for k, _ in sorted(enumerate(names), key=lambda kv: imp[kv[1]], reverse=True)][:60]
skip_onehot = [k for k, nme in enumerate(names) if not (nme.startswith("hour_oh") or nme.startswith("dow_oh"))]
edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def evaluate(label, cols, th=0.45):
    per_window = []
    tot = [0, 0, 0, 0]  # long, short, hits, scored
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi and i in labels]
        train_set = [i for i in idxs if i < lo and i in labels]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid and i in labels]
            test_set = [i for i in idxs if mid <= i < hi and i in labels]
        model = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
        model.fit(X[[pos[i] for i in train_set]][:, cols], np.array([labels[i] for i in train_set]))
        proba = model.predict_proba(X[[pos[i] for i in test_set]][:, cols])
        classes = [str(c) for c in model.classes_]
        li = classes.index("long") if "long" in classes else None
        si = classes.index("short") if "short" in classes else None
        wn = [0, 0, 0, 0]
        for row, k in enumerate(test_set):
            lp = float(proba[row][li]) if li is not None else 0.0
            sp = float(proba[row][si]) if si is not None else 0.0
            if max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            wn[3] += 1; wn[2] += int(target_long[k] if d == "long" else target_short[k])
            wn[0] += int(d == "long"); wn[1] += int(d == "short")
        per_window.append(wn)
        for j in range(4):
            tot[j] += wn[j]
    acc = 100.0 * tot[2] / tot[3] if tot[3] else 0.0
    print(f"{label:24s} cols={len(cols):2d} th={th:.2f} long={tot[0]} short={tot[1]} signals={tot[3]} acc={acc:.1f}%")
    print("  per-window signals/acc:", [
        f"W{i+1} {pw[3]}/{(100.0*pw[2]/pw[3]) if pw[3] else 0:.1f}%" for i, pw in enumerate(per_window)
    ])


evaluate("old75", list(range(len(names))), 0.45)
evaluate("drop_onehot", skip_onehot, 0.45)
evaluate("top60", top60, 0.45)
evaluate("old75", list(range(len(names))), 0.47)
evaluate("top60", top60, 0.47)
