"""Second tuning pass: RF variants, per-direction thresholds and ensembles."""

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
HORIZON = 5
TH_LABEL = 0.5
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

labels = {}
target_long = {}
target_short = {}
for i in idxs:
    if i + HORIZON < n and atr[i] > 0:
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= TH_LABEL else ("short" if fwd <= -TH_LABEL else "flat")
        target_long[i] = fwd >= 0.5
        target_short[i] = fwd <= -0.5

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]


def walk_predict(model_factory):
    preds = {}
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi and i in labels]
        train_set = [i for i in idxs if i < lo and i in labels]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid and i in labels]
            test_set = [i for i in idxs if mid <= i < hi and i in labels]
        Xtr = X[[pos[i] for i in train_set]]
        ytr = np.array([labels[i] for i in train_set])
        Xte = X[[pos[i] for i in test_set]]
        model = model_factory()
        model.fit(Xtr, ytr)
        proba = model.predict_proba(Xte)
        classes = [str(c) for c in model.classes_]
        for row, i in enumerate(test_set):
            lp = float(proba[row][classes.index("long")]) if "long" in classes else 0.0
            sp = float(proba[row][classes.index("short")]) if "short" in classes else 0.0
            preds[i] = (lp, sp)
    return preds


def report(name, preds, thresholds=(0.40, 0.45, 0.50, 0.55, 0.60)):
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


def rf_factory(**kw):
    def make():
        params = dict(n_estimators=200, max_depth=8, min_samples_leaf=20, random_state=42, n_jobs=-1)
        params.update(kw)
        return RandomForestClassifier(**params)
    return make


def et_factory(**kw):
    def make():
        params = dict(n_estimators=200, max_depth=10, min_samples_leaf=20, random_state=42, n_jobs=-1)
        params.update(kw)
        return ExtraTreesClassifier(**params)
    return make


configs = [
    ("RF depth4 leaf20", rf_factory(max_depth=4)),
    ("RF depth6 leaf20", rf_factory(max_depth=6)),
    ("RF depth8 leaf10", rf_factory(max_depth=8, min_samples_leaf=10)),
    ("RF depth10 leaf30", rf_factory(max_depth=10, min_samples_leaf=30)),
    ("RF depth8 balanced", rf_factory(max_depth=8, class_weight="balanced_subsample")),
    ("ET depth8", et_factory(max_depth=8)),
]
all_preds = {}
for name, factory in configs:
    print("training", name, flush=True)
    preds = walk_predict(factory)
    all_preds[name] = preds
    report(name, preds)

# Simple ensemble average of RF depth6 + RF depth8 balanced + ET depth8
ens = {}
for i in target_long:
    parts = [all_preds[k][i] for k in ("RF depth6 leaf20", "RF depth8 balanced", "ET depth8") if i in all_preds[k]]
    if not parts:
        continue
    ens[i] = (sum(p[0] for p in parts) / len(parts), sum(p[1] for p in parts) / len(parts))
report("Ensemble RF6 + RFbal + ET8", ens)

# Per-direction thresholds on ensemble: check long/short counts and acc
print("\n=== Ensemble per-direction thresholds ===")
for th_l, th_s in ((0.45, 0.45), (0.50, 0.45), (0.55, 0.45), (0.60, 0.45), (0.50, 0.50), (0.55, 0.50)):
    ln = sn = hits = scored = 0
    lhits = lscored = shits = sscored = 0
    for i, (lp, sp) in ens.items():
        if i not in target_long:
            continue
        if lp >= sp and lp >= th_l:
            d = "long"
        elif sp > lp and sp >= th_s:
            d = "short"
        else:
            continue
        scored += 1
        ok = target_long[i] if d == "long" else target_short[i]
        hits += int(ok)
        if d == "long":
            ln += 1; lscored += 1; lhits += int(ok)
        else:
            sn += 1; sscored += 1; shits += int(ok)
    acc = 100.0 * hits / scored if scored else 0.0
    print(
        f"  long_th={th_l:.2f} short_th={th_s:.2f}: long={ln:5d} short={sn:5d} "
        f"signals={scored:5d} acc={acc:5.1f}% "
        f"(long {100.0*lhits/max(1,lscored):.1f}%, short {100.0*shits/max(1,sscored):.1f}%)"
    )
