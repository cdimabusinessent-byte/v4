"""Learned model on saved labels: can a classifier beat 42% precision?

Builds features from bars up to t, target = label (long/short/flat).
Walk-forward: train on data before each test window, test on the window.
Reports precision per class and feature importances.
"""
import json, math, time
import numpy as np
from pathlib import Path
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
LAB = ROOT / "scratchpad" / "labels.json"

payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens = np.array([float(b[1]) for b in bars])
highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars])
closes = np.array([float(b[4]) for b in bars])

labdata = json.loads(LAB.read_text())
labels_map = {l["idx"]: l["label"] for l in labdata["labels"]}
WARMUP = 60
HORIZON = labdata["horizon"]

def ema(arr, n):
    out = np.empty_like(arr, dtype=float)
    k = 2/(n+1)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = arr[i]*k + out[i-1]*(1-k)
    return out

ema5 = ema(closes, 5)
ema20 = ema(closes, 20)
ema50 = ema(closes, 50)
macd_line = ema(closes, 12) - ema(closes, 26)
signal_line = ema(macd_line, 9)
macd_hist = macd_line - signal_line

# RSI
def rsi_series(closes, period=14):
    d = np.diff(closes)
    gains = np.where(d>0, d, 0.0)
    losses = np.where(d<0, -d, 0.0)
    ag = np.zeros(len(closes)); al = np.zeros(len(closes))
    ag[period] = gains[:period].mean()
    al[period] = losses[:period].mean()
    for i in range(period+1, len(closes)):
        ag[i] = (ag[i-1]*(period-1)+gains[i-1])/period
        al[i] = (al[i-1]*(period-1)+losses[i-1])/period
    rs = np.where(al==0, 100.0, ag/al)
    rsi = 100 - (100/(1+rs))
    rsi[:period] = 50.0
    return rsi
rsi = rsi_series(closes)

# ATR
def atr_series(highs, lows, closes, period=14):
    tr = np.zeros(len(closes))
    tr[0] = highs[0]-lows[0]
    for i in range(1, len(closes)):
        tr[i] = max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
    atr = np.zeros(len(closes))
    atr[period-1] = tr[:period].mean()
    for i in range(period, len(closes)):
        atr[i] = (atr[i-1]*(period-1)+tr[i])/period
    return atr, tr
atr, tr = atr_series(highs, lows, closes)

# VWAP rolling 20
vwap = np.zeros(len(closes))
for i in range(len(closes)):
    s = max(0, i-19)
    tp = (highs[s:i+1]+lows[s:i+1]+closes[s:i+1])/3.0
    vwap[i] = tp.mean()  # equal weight (volume unavailable)

# build feature matrix for labelled bars
indices = sorted(labels_map.keys())
X = []
y = []
for i in indices:
    if i < WARMUP or i >= len(closes)-HORIZON:
        continue
    f = [
        (closes[i]-ema20[i])/ (atr[i]+1e-9),          # dist to ema20 in ATR
        (ema5[i]-ema20[i])/(atr[i]+1e-9),            # ema5-ema20
        (ema20[i]-ema50[i])/(atr[i]+1e-9),           # ema20-ema50
        (ema20[i]-ema20[i-5])/(atr[i]+1e-9) if i>=5 else 0.0,  # ema20 slope
        macd_hist[i],
        macd_hist[i]-macd_hist[i-1] if i>=1 else 0.0, # hist change
        rsi[i],
        (rsi[i]-rsi[i-3]) if i>=3 else 0.0,
        atr[i]/closes[i],                              # vol ratio
        (atr[i]-atr[i-5])/atr[i] if i>=5 and atr[i]>0 else 0.0,  # vol change
        (closes[i]-closes[i-1])/ (atr[i]+1e-9),       # 1-bar return
        (closes[i]-closes[i-3])/ (atr[i]+1e-9) if i>=3 else 0.0,
        (closes[i]-closes[i-5])/ (atr[i]+1e-9) if i>=5 else 0.0,
        (closes[i]-opens[i])/(atr[i]+1e-9),            # body
        (highs[i]-max(opens[i],closes[i]))/(atr[i]+1e-9),  # upper wick
        (min(opens[i],closes[i])-lows[i])/(atr[i]+1e-9),   # lower wick
        (closes[i]-vwap[i])/(atr[i]+1e-9),            # dist to vwap
        # ADX proxy: use abs(ema5-ema20)/atr as trend strength
        abs(ema5[i]-ema20[i])/(atr[i]+1e-9),
    ]
    X.append(f)
    y.append(labels_map[i])

X = np.array(X)
y = np.array(y)
# align indices
idxs = [i for i in indices if i >= WARMUP and i < len(closes)-HORIZON]

print(f"Samples: {len(X)}  features: {X.shape[1]}")
from collections import Counter
print("Class balance:", Counter(y))

# walk-forward splits by index position
# W1: idxs < 1560, W2: 1560..3060, W3: 3060..
def split_indices(idxs):
    w1 = [i for i in idxs if i < 1560]
    w2 = [i for i in idxs if 1560 <= i < 3060]
    w3 = [i for i in idxs if i >= 3060]
    return w1, w2, w3
w1i, w2i, w3i = split_indices(idxs)

def get_Xy(idxs_subset):
    mask = np.array([i in set(idxs_subset) for i in idxs])
    return X[mask], y[mask]

feature_names = ["dist_ema20", "ema5-ema20", "ema20-ema50", "ema20_slope5",
                 "macd_hist", "hist_change", "rsi", "rsi_change3",
                 "vol_ratio", "vol_change5", "ret1", "ret3", "ret5",
                 "body", "upper_wick", "lower_wick", "dist_vwap", "trend_str"]

# Walk-forward evaluation
for model_name, model in [("RandomForest", RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42, n_jobs=-1)),
                          ("GradientBoosting", GradientBoostingClassifier(n_estimators=200, random_state=42))]:
    print(f"\n========== {model_name} ==========")
    # Fold 1: train on first 20% of W1 (warmup+), test on rest of W1
    # Use simpler: train on data before test window
    folds = [
        ("W1", list(range(WARMUP, 1560)), w1i),
        ("W2", list(range(WARMUP, 1560+ (3060-1560)//2)), w2i),  # train on W1 + half W2? no
    ]
    # Proper: train on all bars before test window
    test_sets = [("W1", w1i, range(WARMUP, 600)),   # train on 60..600
                 ("W2", w2i, range(WARMUP, 1560)),   # train on 60..1560
                 ("W3", w3i, range(WARMUP, 3060))]   # train on 60..3060

    for tname, test_idx_list, train_range in test_sets:
        train_idx_list = [i for i in idxs if i in set(train_range)]
        Xtr, ytr = get_Xy(train_idx_list)
        Xte, yte = get_Xy(test_idx_list)
        if len(Xtr) < 50 or len(Xte) < 50:
            print(f"  {tname}: insufficient data"); continue
        pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
        pipe.fit(Xtr, ytr)
        pred = pipe.predict(Xte)
        # precision per class
        from collections import Counter
        for cls in ["long", "short"]:
            mask = pred == cls
            if mask.sum() == 0:
                print(f"  {tname} {cls}: 0 predictions")
                continue
            acc = (yte[mask] == cls).sum()
            prec = acc / mask.sum()
            print(f"  {tname} {cls}: n_pred={mask.sum():4d}  accurate={acc:4d}  precision={prec:5.1%}  (support in test: {(yte==cls).sum()})")
        # overall accuracy
        overall = (pred == yte).mean()
        print(f"  {tname} overall accuracy={overall:5.1%}  (baseline majority={(Counter(yte).most_common(1)[0][1]/len(yte)):5.1%})")

    # feature importances on full data (for reference)
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(X, y)
    if hasattr(pipe.named_steps["clf"], "feature_importances_"):
        imp = pipe.named_steps["clf"].feature_importances_
        order = np.argsort(imp)[::-1]
        print(f"\n  Feature importances (full data):")
        for k in order[:8]:
            print(f"    {feature_names[k]:16s} {imp[k]:.4f}")
print("\nDone.")
