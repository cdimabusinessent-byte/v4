"""Walk-forward experiments for the signal engine on 3y live EURUSDz H1.

Compares model types, feature sets and label/scoring settings. Reports
out-of-sample signal counts and accuracy at several confidence thresholds.
"""

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.ensemble import (
    ExtraTreesClassifier,
    GradientBoostingClassifier,
    HistGradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.metrics import accuracy_score

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
HORIZON = 5
ATR_THRESHOLD = 0.5
WARMUP = 60
N_WINDOWS = 4


def atr_series(highs, lows, closes, period=14):
    n = len(closes)
    tr = np.zeros(n)
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    a = np.zeros(n)
    a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


def main():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = np.array([float(b[0]) for b in bars])
    opens = np.array([float(b[1]) for b in bars])
    highs = np.array([float(b[2]) for b in bars])
    lows = np.array([float(b[3]) for b in bars])
    closes = np.array([float(b[4]) for b in bars])
    volumes = np.array([float(b[5]) for b in bars])
    n = len(closes)
    atr = atr_series(highs, lows, closes)

    matrix = compute_feature_matrix(
        opens.tolist(), highs.tolist(), lows.tolist(), closes.tolist(), volumes.tolist(), times.tolist()
    )
    idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
    X = np.array([matrix[i] for i in idxs], dtype=float)
    feature_names = list(FEATURE_NAMES)

    labels = {}
    for i in idxs:
        if i + HORIZON >= n or atr[i] <= 0:
            continue
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
    print("bars:", n, "labelled:", len(labels), "label counts:", Counter(labels.values()), flush=True)

    pos = {i: k for k, i in enumerate(idxs)}
    label_idx = [i for i in idxs if i in labels]
    y_all = np.array([labels[i] for i in label_idx])
    X_all = np.array([matrix[i] for i in label_idx], dtype=float)

    # Forward return boolean for accuracy: did price move >= 0.5 ATR in direction?
    def correct_mask(i):
        fwd = closes[i + HORIZON] - closes[i]
        thr = ATR_THRESHOLD * atr[i]
        return (fwd >= thr, fwd <= -thr)  # (long_ok, short_ok)

    # Window edges match learned_model_v3.py.
    edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

    feature_sets = {
        "full75": list(range(len(feature_names))),
        "no_onehot": [k for k, name in enumerate(feature_names) if not (name.startswith("hour_oh") or name.startswith("dow_oh"))],
    }

    def make_model(kind, seed=42):
        if kind == "gb":
            return GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=seed)
        if kind == "gb_balanced":
            return GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=seed)
        if kind == "histgb":
            return HistGradientBoostingClassifier(max_iter=200, max_depth=3, learning_rate=0.05, random_state=seed)
        if kind == "rf":
            return RandomForestClassifier(n_estimators=200, max_depth=8, min_samples_leaf=20, random_state=seed, n_jobs=-1)
        if kind == "et":
            return ExtraTreesClassifier(n_estimators=200, max_depth=10, min_samples_leaf=20, random_state=seed, n_jobs=-1)
        raise ValueError(kind)

    def walk_predict(kind, cols, task, sample_weight_balanced=False):
        """Return dict idx -> (long_prob, short_prob) using prior-window training."""
        preds = {}
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in label_idx if lo <= i < hi]
            if not test_set:
                continue
            train_set = [i for i in label_idx if i < lo]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in label_idx if lo <= i < mid]
                test_set = [i for i in label_idx if mid <= i < hi]
            ktr = [pos[i] for i in train_set]
            kte = [pos[i] for i in test_set]
            Xtr = X_all[ktr][:, cols]
            Xte = X_all[kte][:, cols]
            if task == "3class":
                ytr = y_all[ktr]
            else:
                # binary long/short on non-flat rows
                mask = y_all[ktr] != "flat"
                Xtr = Xtr[mask]
                ytr = y_all[ktr][mask]
            model = make_model(kind)
            sw = None
            if sample_weight_balanced:
                cnt = Counter(ytr)
                total = len(ytr)
                sw = np.array([total / (len(cnt) * cnt[lbl]) for lbl in ytr])
            try:
                model.fit(Xtr, ytr, sample_weight=sw) if sw is not None else model.fit(Xtr, ytr)
            except TypeError:
                model.fit(Xtr, ytr)
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            for row, k in enumerate(kte):
                i = idxs[k]
                if task == "3class":
                    lp = float(proba[row][classes.index("long")]) if "long" in classes else 0.0
                    sp = float(proba[row][classes.index("short")]) if "short" in classes else 0.0
                else:
                    sp = float(proba[row][classes.index("short")]) if "short" in classes else 0.0
                    lp = 1.0 - sp
                preds[i] = (lp, sp)
        return preds

    def report_3class(name, preds):
        print(f"\n=== {name} ===", flush=True)
        for mode in ("raw", "cond"):
            for th in (0.50, 0.55, 0.60, 0.65, 0.70):
                long_n = short_n = hits = scored = 0
                for i, (lp, sp) in preds.items():
                    if i not in labels:
                        continue
                    d = "long" if lp >= sp else "short"
                    conf = max(lp, sp) if mode == "raw" else max(lp, sp) / ((lp + sp) + 1e-9)
                    l_ok, s_ok = correct_mask(i)
                    if mode == "raw":
                        # raw threshold: require directional confidence AND be the max class overall is unknown;
                        # use max(lp,sp) to match current engine.
                        pass
                    if conf < th:
                        continue
                    if d == "long":
                        long_n += 1
                        p = lp
                    else:
                        short_n += 1
                        p = sp
                    scored += 1
                    hits += int(l_ok if d == "long" else s_ok)
                acc = 100.0 * hits / scored if scored else 0.0
                print(
                    f"  {mode:4s} th={th:.2f}: long={long_n:5d} short={short_n:5d} "
                    f"signals={long_n+short_n:5d} acc={acc:5.1f}%",
                    flush=True,
                )

    def report_binary(name, preds):
        print(f"\n=== {name} ===", flush=True)
        for th in (0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
            long_n = short_n = hits = scored = 0
            for i, (lp, sp) in preds.items():
                if i not in labels:
                    continue
                conf = max(lp, sp)
                if conf < th:
                    continue
                d = "long" if lp >= sp else "short"
                l_ok, s_ok = correct_mask(i)
                if d == "long":
                    long_n += 1
                else:
                    short_n += 1
                scored += 1
                hits += int(l_ok if d == "long" else s_ok)
            acc = 100.0 * hits / scored if scored else 0.0
            print(
                f"  th={th:.2f}: long={long_n:5d} short={short_n:5d} "
                f"signals={long_n+short_n:5d} acc={acc:5.1f}%",
                flush=True,
            )

    configs = [
        ("3class", "gb", "full75", False, "3class GB full75"),
        ("3class", "gb", "no_onehot", False, "3class GB no_onehot"),
        ("3class", "gb_balanced", "full75", True, "3class GB balanced full75"),
        ("3class", "histgb", "full75", False, "3class HistGB full75"),
        ("3class", "rf", "full75", False, "3class RF full75"),
        ("3class", "et", "full75", False, "3class ET full75"),
    ]
    for task, kind, fset, bal, label in configs:
        print(f"\nTraining {label} ...", flush=True)
        preds = walk_predict(kind, feature_sets[fset], "3class", sample_weight_balanced=bal)
        report_3class(label, preds)

    for kind, fset, label in [
        ("gb", "full75", "binary GB full75"),
        ("histgb", "full75", "binary HistGB full75"),
        ("rf", "full75", "binary RF full75"),
        ("et", "full75", "binary ET full75"),
    ]:
        print(f"\nTraining {label} ...", flush=True)
        preds = walk_predict(kind, feature_sets[fset], "binary")
        report_binary(label, preds)


if __name__ == "__main__":
    main()
