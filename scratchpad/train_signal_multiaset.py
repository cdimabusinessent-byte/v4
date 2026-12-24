from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS

DATA = ROOT / "data" / "recorded" / "multiaset_h1.npz"
MODEL = ROOT / "artifacts" / "signal_model_v2.pkl"
N_WINDOWS = 4
HORIZON = 5
ATR_THRESHOLD = 0.5


def ece(xs, ys, n_bins=10):
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    if len(xs) == 0:
        return float("nan")
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    total = 0.0
    n = len(xs)
    for b in range(n_bins):
        lo, hi = bins[b], bins[b + 1]
        mask = (xs >= lo) & (xs < hi) if b < n_bins - 1 else (xs >= lo) & (xs <= hi)
        if mask.sum() == 0:
            continue
        conf = xs[mask].mean()
        acc = ys[mask].mean()
        total += (mask.sum() / n) * abs(conf - acc)
    return float(total)


def main():
    d = np.load(DATA, allow_pickle=True)
    X = d["X"]
    y = d["y"]
    ac = d["asset_class"]
    ts = d["timestamp"]
    feature_names = [str(x) for x in d["feature_names"]]
    asset_classes = [str(x) for x in d["asset_classes"]]
    n = len(X)
    print("rows:", n, "features:", len(feature_names))

    # Time-sort for causal walk-forward.
    order = np.argsort(ts)
    X = X[order]
    y = y[order]
    ac = ac[order]
    ts = ts[order]

    edges = [60 + k * (n - 60) // N_WINDOWS for k in range(N_WINDOWS + 1)]
    print("edges:", edges)

    # Collect out-of-sample predictions for calibration.
    calib_points = {c: {"x": [], "y": []} for c in asset_classes}

    for w in range(N_WINDOWS):
        lo = edges[w]
        mid = edges[w + 1]
        if w + 1 >= len(edges):
            break
        hi = edges[w + 2] if w + 2 < len(edges) else n
        train_idx = np.arange(0, mid)
        test_idx = np.arange(mid, hi)
        if len(train_idx) < 200 or len(test_idx) < 50:
            continue
        Xtr, ytr = X[train_idx], y[train_idx]
        Xte, yte = X[test_idx], y[test_idx]
        ate = ac[test_idx]
        model = RandomForestClassifier(
            n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1
        )
        model.fit(Xtr, ytr)
        proba = model.predict_proba(Xte)
        classes = [str(c) for c in model.classes_]
        ci_long = classes.index("long") if "long" in classes else None
        ci_short = classes.index("short") if "short" in classes else None
        preds = model.predict(Xte)
        # Per-asset-class accuracy.
        for c in asset_classes:
            mask = ate == c
            if mask.sum() == 0:
                continue
            acc = float((preds[mask] == yte[mask]).mean())
            print(f"  window {w} {c}: n={mask.sum()} acc={acc:.4f}")
        # Collect calibration points.
        for j in range(len(test_idx)):
            p = proba[j]
            long_p = float(p[ci_long]) if ci_long is not None else 0.0
            short_p = float(p[ci_short]) if ci_short is not None else 0.0
            direction = "long" if long_p >= short_p else "short"
            conf = max(long_p, short_p)
            correct = 1.0 if direction == yte[j] else 0.0
            calib_points[ate[j]]["x"].append(conf)
            calib_points[ate[j]]["y"].append(correct)
        overall_acc = float((preds == yte).mean())
        print(f"  window {w}: train={len(train_idx)} test={len(test_idx)} acc={overall_acc:.4f}")

    # Fit isotonic calibrators per asset class.
    calibrators = {}
    print("\nCalibration (ECE):")
    for c in asset_classes:
        pts = calib_points[c]
        xs = np.array(pts["x"])
        ys = np.array(pts["y"])
        if len(xs) < 50:
            print(f"  {c}: too few points ({len(xs)})")
            continue
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        iso.fit(xs, ys)
        calibrators[c] = iso
        # ECE uncalibrated
        ece_uncal = ece(xs, ys)
        cal_xs = iso.predict(xs)
        ece_cal = ece(cal_xs, ys)
        print(f"  {c}: n={len(xs)} ECE_uncal={ece_uncal:.4f} ECE_cal={ece_cal:.4f}")

    # Final model on all data.
    print("\nTraining final model on all rows...")
    final_model = RandomForestClassifier(
        n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1
    )
    final_model.fit(X, y)
    classes = [str(c) for c in final_model.classes_]
    bundle = {
        "model": final_model,
        "feature_names": feature_names,
        "classes": classes,
        "calibrators": calibrators,
        "asset_classes": asset_classes,
    }
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with MODEL.open("wb") as handle:
        pickle.dump(bundle, handle)
    print("saved", MODEL, "classes:", classes, "calibrators:", list(calibrators.keys()))


if __name__ == "__main__":
    main()
