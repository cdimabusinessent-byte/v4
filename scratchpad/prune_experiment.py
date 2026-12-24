"""Feature importance and pruning experiment for signal engine on 3y live data."""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scratchpad"))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix
from lux_experiment import atr_series, compute_lux_features

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
WARMUP = 60
N_WINDOWS = 4
HORIZON = 5
ATR_THRESHOLD = 0.5


def main():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = [float(b[0]) for b in bars]
    opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    n = len(closes)
    atr = atr_series(highs, lows, closes)
    old_matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    lux = compute_lux_features(times, opens, highs, lows, closes, volumes, atr)
    lux_names = list(lux.keys())
    old_names = list(FEATURE_NAMES)
    all_names = old_names + lux_names
    idxs = [i for i in range(MIN_BARS - 1, n) if old_matrix[i] is not None]
    old_X = np.array([old_matrix[i] for i in idxs], dtype=float)
    lux_X = np.array([[lux[k][i] for k in lux_names] for i in idxs], dtype=float)
    all_X = np.hstack([old_X, lux_X])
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
    Xfit = np.array([all_X[pos[i]] for i in labeled_idx])
    yfit = np.array([labels[i] for i in labeled_idx])

    full = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
    full.fit(Xfit, yfit)
    imp = sorted(zip(full.feature_importances_, all_names), reverse=True)
    print("Top 30 features by importance (all data; insight only):")
    for v, name in imp[:30]:
        tag = "NEW" if name in lux_names else "old"
        print(f"  {tag:3s} {name:28s} {v:.4f}")
    print("\nZero/near-zero importances (<0.002):")
    print([name for v, name in imp if v < 0.002])
    new_imp = [(v, name) for v, name in imp if name in lux_names]
    print("\nLux feature importances:")
    for v, name in new_imp:
        print(f"  {name:28s} {v:.4f}")

    edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

    def eval_set(label, cols, thresholds=(0.45, 0.50, 0.55)):
        preds = {}
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in idxs if lo <= i < hi and i in labels]
            train_set = [i for i in idxs if i < lo and i in labels]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in idxs if lo <= i < mid and i in labels]
                test_set = [i for i in idxs if mid <= i < hi and i in labels]
            Xtr = all_X[[pos[i] for i in train_set]][:, cols]
            ytr = np.array([labels[i] for i in train_set])
            Xte = all_X[[pos[i] for i in test_set]][:, cols]
            model = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            model.fit(Xtr, ytr)
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            li = classes.index("long") if "long" in classes else None
            si = classes.index("short") if "short" in classes else None
            for row, k in enumerate(test_set):
                preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                            float(proba[row][si]) if si is not None else 0.0)
        for th in thresholds:
            ln = sn = hits = scored = 0
            for i, (lp, sp) in preds.items():
                if max(lp, sp) < th:
                    continue
                d = "long" if lp >= sp else "short"
                scored += 1; hits += int(target_long[i] if d == "long" else target_short[i])
                ln += int(d == "long"); sn += int(d == "short")
            acc = 100.0 * hits / scored if scored else 0.0
            print(f"{label:34s} th={th:.2f} long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)

    old_cols = list(range(len(old_names)))
    print("\n--- Current feature set baseline ---")
    eval_set("current", old_cols)

    # Old75 plus each top new feature individually (top 5 by importance among NEW).
    print("\n--- Old75 + single Lux feature ---")
    for _, name in new_imp[:6]:
        idx = all_names.index(name)
        eval_set(f"old75+{name}", old_cols + [idx], thresholds=(0.45,))

    # Dynamic pruning on old features only, top-K by training importance.
    print("\n--- Old75 only, top-K by training-window importance ---")
    for K in (30, 40, 50, 60):
        preds = {}
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in idxs if lo <= i < hi and i in labels]
            train_set = [i for i in idxs if i < lo and i in labels]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in idxs if lo <= i < mid and i in labels]
                test_set = [i for i in idxs if mid <= i < hi and i in labels]
            Xtr_full = old_X[[pos[i] for i in train_set]]
            ytr = np.array([labels[i] for i in train_set])
            probe = RandomForestClassifier(n_estimators=150, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            probe.fit(Xtr_full, ytr)
            top = np.argsort(probe.feature_importances_)[::-1][:K]
            model = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            model.fit(Xtr_full[:, top], ytr)
            Xte = old_X[[pos[i] for i in test_set]][:, top]
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            li = classes.index("long") if "long" in classes else None
            si = classes.index("short") if "short" in classes else None
            for row, k in enumerate(test_set):
                preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                            float(proba[row][si]) if si is not None else 0.0)
        for th in (0.45, 0.50):
            ln = sn = hits = scored = 0
            for i, (lp, sp) in preds.items():
                if max(lp, sp) < th:
                    continue
                d = "long" if lp >= sp else "short"
                scored += 1; hits += int(target_long[i] if d == "long" else target_short[i])
                ln += int(d == "long"); sn += int(d == "short")
            acc = 100.0 * hits / scored if scored else 0.0
            print(f"old75 top-{K:<2d} th={th:.2f} long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)


if __name__ == "__main__":
    main()
