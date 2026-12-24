"""v3: v2 features + session and regime features. Walk-forward across datasets.

env: DATA_FILE, N_WINDOWS
"""
import json, math, os, sys
from pathlib import Path
from collections import Counter
import numpy as np
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import (
    FEATURE_NAMES,
    MIN_BARS,
    compute_feature_matrix,
)

DATA = ROOT / "data" / "recorded" / os.environ.get("DATA_FILE", "eurusdz_1h.json")
N_WINDOWS = int(os.environ.get("N_WINDOWS", "4"))
HORIZON = 5; THRESHOLD_ATR = 0.5; WARMUP = 60

payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([b[0] for b in bars], dtype=float)
opens = np.array([float(b[1]) for b in bars]); highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars]); closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars]); N = len(closes)
print("Bars:", N)

def atr_series(h, l, c, period=14):
    tr = np.zeros(len(c)); tr[0] = h[0] - l[0]
    for i in range(1, len(c)):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(len(c)); a[period - 1] = tr[:period].mean()
    for i in range(period, len(c)):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a
atr = atr_series(highs, lows, closes)
atr20 = atr_series(highs, lows, closes, 20)

labels_map = {}
for i in range(WARMUP, N - HORIZON):
    a = atr[i]
    if a <= 0:
        continue
    fwd = (closes[i + HORIZON] - closes[i]) / a
    labels_map[i] = "long" if fwd >= THRESHOLD_ATR else ("short" if fwd <= -THRESHOLD_ATR else "flat")
print("Labelled:", len(labels_map), Counter(labels_map.values()))

# Shared feature matrix (single source of truth).
matrix = compute_feature_matrix(
    [float(x) for x in opens],
    [float(x) for x in highs],
    [float(x) for x in lows],
    [float(x) for x in closes],
    [float(x) for x in volumes],
    [float(x) for x in times],
)

idxs = sorted(i for i in labels_map if matrix[i] is not None)
feature_names = list(FEATURE_NAMES)
X = np.array([matrix[i] for i in idxs], dtype=float)
y = np.array([labels_map[i] for i in idxs])
# Keep the full feature set for model saving, independent of BASELINE.
X_full = X.copy()
feature_names_full = list(feature_names)
idx_pos = {i: k for k, i in enumerate(idxs)}

def get_Xy(sub):
    pos = [idx_pos[i] for i in sub]
    return X[pos], y[pos]

edges = [WARMUP + k * (N - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]
windows = []
for k in range(N_WINDOWS):
    lo, hi = edges[k], edges[k + 1]
    windows.append((f"Win{k + 1} {lo}-{hi}", [i for i in idxs if lo <= i < hi], lo, hi))

# BASELINE=1: drop session and regime features for a fair comparison
if os.environ.get("BASELINE") == "1":
    drop = {"hour_sin", "hour_cos", "hour_num", "hour_sin2", "hour_cos2", "dow",
            "atr_pct100", "rv20", "range_pos50", "atr_over_atr20", "ema200_slope5"}
    keep_idx = [k for k, name in enumerate(feature_names) if name not in drop]
    feature_names = [feature_names[k] for k in keep_idx]
    X = X[:, keep_idx]
print("Features:", len(feature_names))

model = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
th = 0.5
print(f"\n========== v3 GradientBoosting {os.environ.get('BASELINE','0')=='1' and 'BASELINE' or 'FULL'} ({DATA.name}, {N_WINDOWS} windows) ==========")
for wname, test_set, lo, hi in windows:
    train_set = [i for i in idxs if i < lo]
    if len(train_set) < 200:
        mid = lo + (hi - lo) // 2
        train_set = [i for i in idxs if lo <= i < mid]
        test_set = [i for i in idxs if mid <= i < hi]
    if len(test_set) < 50:
        continue
    Xtr, ytr = get_Xy(train_set); Xte, yte = get_Xy(test_set)
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(Xtr, ytr); probs = pipe.predict_proba(Xte)
    classes = list(pipe.named_steps["clf"].classes_)
    w_months = (times[test_set[-1]] - times[test_set[0]]) / (86400 * 30.44)
    print(f"\n--- {wname} (bars={len(test_set)}, ~{w_months:.1f} mo) ---")
    for cls in ["long", "short"]:
        ci = classes.index(cls); ps = probs[:, ci]
        sel = [k for k in range(len(test_set)) if ps[k] >= th]
        if not sel:
            print(f"  {cls}: n=0"); continue
        n = len(sel); prec = sum(1 for k in sel if yte[k] == cls) / n
        print(f"  {cls:5s} th0.5: n={n:4d} prec={prec:5.1%} sig/mo={n / w_months:5.1f}")
        for t in (0.6, 0.7):
            sel2 = [k for k in range(len(test_set)) if ps[k] >= t]
            if len(sel2) >= 15:
                p2 = sum(1 for k in sel2 if yte[k] == cls) / len(sel2)
                print(f"        th{t}: n={len(sel2):4d} prec={p2:5.1%} sig/mo={len(sel2) / w_months:5.1f}")

# Optional: persist a trained model file for SignalEngine.
# Always train on the full feature set, ignoring BASELINE.
if os.environ.get("SAVE_MODEL") == "1":
    import pickle
    from sklearn.pipeline import Pipeline
    model_path = ROOT / "artifacts" / "signal_model.pkl"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    final_pipe = Pipeline([("scaler", StandardScaler()), ("clf", GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42))])
    final_pipe.fit(X_full, y)
    fitted_classes = [str(c) for c in final_pipe.named_steps["clf"].classes_]
    bundle = {"model": final_pipe, "feature_names": feature_names_full, "classes": fitted_classes}
    with model_path.open("wb") as handle:
        pickle.dump(bundle, handle)
    print(f"\nSaved model to {model_path}")
    print("Features:", len(feature_names_full), "Classes:", fitted_classes)
