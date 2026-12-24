"""Sweep training label horizon/threshold and model on 3y live EURUSDz H1.

All configs are evaluated on the fixed report target: 5-bar horizon, 0.5 ATR.
"""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import MIN_BARS, compute_feature_matrix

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
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}

# Fixed report target
target_long = {}
target_short = {}
for i in idxs:
    if i + 5 < n and atr[i] > 0:
        fwd = (closes[i + 5] - closes[i]) / atr[i]
        target_long[i] = fwd >= 0.5
        target_short[i] = fwd <= -0.5

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def make_labels(H, TH):
    lab = {}
    for i in idxs:
        if i + H < n and atr[i] > 0:
            fwd = (closes[i + H] - closes[i]) / atr[i]
            lab[i] = "long" if fwd >= TH else ("short" if fwd <= -TH else "flat")
    return lab


def evaluate(name, preds):
    best = []
    for th in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70):
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if i not in target_long:
                continue
            if max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            scored += 1
            hits += int(target_long[i] if d == "long" else target_short[i])
            if d == "long":
                ln += 1
            else:
                sn += 1
        acc = 100.0 * hits / scored if scored else 0.0
        best.append((scored, acc, th, ln, sn))
    print(f"\n=== {name} ===")
    for scored, acc, th, ln, sn in best:
        print(f"  th={th:.2f}: long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)


def walk_predict(kind, lab):
    preds = {}
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi and i in lab]
        train_set = [i for i in idxs if i < lo and i in lab]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid and i in lab]
            test_set = [i for i in idxs if mid <= i < hi and i in lab]
        if not test_set or not train_set:
            continue
        Xtr = X[[pos[i] for i in train_set]]
        ytr = np.array([lab[i] for i in train_set])
        Xte = X[[pos[i] for i in test_set]]
        if kind == "histgb":
            model = HistGradientBoostingClassifier(max_iter=150, max_depth=3, learning_rate=0.05, random_state=42)
        elif kind == "rf":
            model = RandomForestClassifier(n_estimators=150, max_depth=8, min_samples_leaf=20, random_state=42, n_jobs=-1)
        model.fit(Xtr, ytr)
        proba = model.predict_proba(Xte)
        classes = [str(c) for c in model.classes_]
        for row, k in enumerate(test_set):
            lp = float(proba[row][classes.index("long")]) if "long" in classes else 0.0
            sp = float(proba[row][classes.index("short")]) if "short" in classes else 0.0
            preds[k] = (lp, sp)
    return preds


for H, TH in [(3, 0.5), (5, 0.3), (5, 0.5), (5, 0.75), (10, 0.5), (10, 1.0), (20, 1.0), (20, 1.5)]:
    lab = make_labels(H, TH)
    from collections import Counter
    cnt = Counter(lab.values())
    preds = walk_predict("histgb", lab)
    evaluate(f"HistGB label H={H} TH={TH} counts={dict(cnt)}", preds)

for H, TH in [(5, 0.5), (10, 1.0), (20, 1.0)]:
    lab = make_labels(H, TH)
    preds = walk_predict("rf", lab)
    evaluate(f"RF label H={H} TH={TH}", preds)
