"""Test fixed pruned feature sets on 3y live EURUSDz H1 walk-forward."""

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
    if i + HORIZON < n and atr[i] > 0:
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
        target_long[i] = fwd >= ATR_THRESHOLD
        target_short[i] = fwd <= -ATR_THRESHOLD
labeled_idx = [i for i in idxs if i in labels]
Xfit = np.array([X[pos[i]] for i in labeled_idx])
yfit = np.array([labels[i] for i in labeled_idx])
rf = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
rf.fit(Xfit, yfit)
imp = dict(zip(names, rf.feature_importances_))

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def evaluate(label, cols, thresholds=(0.45, 0.50)):
    for th in thresholds:
        ln = sn = hits = scored = 0
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in idxs if lo <= i < hi and i in labels]
            train_set = [i for i in idxs if i < lo and i in labels]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in idxs if lo <= i < mid and i in labels]
                test_set = [i for i in idxs if mid <= i < hi and i in labels]
            Xtr = X[[pos[i] for i in train_set]][:, cols]
            ytr = np.array([labels[i] for i in train_set])
            Xte = X[[pos[i] for i in test_set]][:, cols]
            model = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            model.fit(Xtr, ytr)
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            li = classes.index("long") if "long" in classes else None
            si = classes.index("short") if "short" in classes else None
            for row, k in enumerate(test_set):
                lp = float(proba[row][li]) if li is not None else 0.0
                sp = float(proba[row][si]) if si is not None else 0.0
                if max(lp, sp) < th:
                    continue
                d = "long" if lp >= sp else "short"
                scored += 1
                hits += int(target_long[k] if d == "long" else target_short[k])
                ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"{label:30s} cols={len(cols):2d} th={th:.2f} long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)


all_cols = list(range(len(names)))
no_onehot = [k for k, nme in enumerate(names) if not (nme.startswith("hour_oh") or nme.startswith("dow_oh"))]
drop_lt002 = [k for k, nme in enumerate(names) if imp[nme] >= 0.002]
top60 = [k for k, _ in sorted(enumerate(names), key=lambda kv: imp[kv[1]], reverse=True)][:60]
top50 = [k for k, _ in sorted(enumerate(names), key=lambda kv: imp[kv[1]], reverse=True)][:50]
core = [k for k, nme in enumerate(names) if nme not in {
    "consec_dir", "ret_sign_consistency5", "rsi_div", "hour_num", "dow",
} and not (nme.startswith("hour_oh") or nme.startswith("dow_oh"))]

evaluate("old75 baseline", all_cols)
evaluate("drop time one-hots", no_onehot)
evaluate("drop importance<0.002", drop_lt002)
evaluate("top60 fixed importance", top60)
evaluate("top50 fixed importance", top50)
evaluate("core (no onehots/weak)", core)
