"""Learned model v2: new feature set (HTF trend, efficiency ratio, structure,
session, volume) tested walk-forward against the saved labels. No engine code."""
import json, math
import numpy as np
from pathlib import Path
from collections import Counter
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
LAB = ROOT / "scratchpad" / "labels.json"

payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([b[0] for b in bars], dtype=float)
opens = np.array([float(b[1]) for b in bars])
highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars])
closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars])

labdata = json.loads(LAB.read_text())
labels_map = {l["idx"]: l["label"] for l in labdata["labels"]}
WARMUP = 60
HORIZON = labdata["horizon"]

def ema(arr, n):
    out = np.empty_like(arr, dtype=float)
    k = 2/(n+1); out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = arr[i]*k + out[i-1]*(1-k)
    return out

ema5 = ema(closes,5); ema20 = ema(closes,20); ema50 = ema(closes,50); ema200 = ema(closes,200)
macd_line = ema(closes,12)-ema(closes,26)
signal_line = ema(macd_line,9)
macd_hist = macd_line - signal_line

def rsi_series(closes, period=14):
    d = np.diff(closes)
    gains = np.where(d>0, d, 0.0); losses = np.where(d<0, -d, 0.0)
    ag = np.zeros(len(closes)); al = np.zeros(len(closes))
    ag[period] = gains[:period].mean(); al[period] = losses[:period].mean()
    for i in range(period+1, len(closes)):
        ag[i] = (ag[i-1]*(period-1)+gains[i-1])/period
        al[i] = (al[i-1]*(period-1)+losses[i-1])/period
    rs = np.divide(ag, al, out=np.full_like(ag, 100.0), where=al!=0)
    rsi = 100 - (100/(1+rs))
    rsi[:period] = 50.0
    return rsi
rsi = rsi_series(closes)

def atr_series(highs, lows, closes, period=14):
    tr = np.zeros(len(closes)); tr[0] = highs[0]-lows[0]
    for i in range(1, len(closes)):
        tr[i] = max(highs[i]-lows[i], abs(highs[i]-closes[i-1]), abs(lows[i]-closes[i-1]))
    atr = np.zeros(len(closes)); atr[period-1] = tr[:period].mean()
    for i in range(period, len(closes)):
        atr[i] = (atr[i-1]*(period-1)+tr[i])/period
    return atr, tr
atr, tr = atr_series(highs, lows, closes)

# VWAP rolling 20 (equal weight)
vwap = np.zeros(len(closes))
for i in range(len(closes)):
    s = max(0, i-19)
    vwap[i] = ((highs[s:i+1]+lows[s:i+1]+closes[s:i+1])/3.0).mean()

# --- HTF trend: resample to 4H and 1D by time bucket ---
def htf_ema_slope(n_bars_per_bucket, ema_period=10, slope_lag=3):
    # bucket index by floor(t / (3600*H)). times are unix seconds.
    bucket_sec = 3600 * n_bars_per_bucket
    bucket = (times // bucket_sec).astype(int)
    # close of each bucket = last close in bucket
    out_slope = np.zeros(len(closes))
    last_close = closes[0]
    # build bucket closes
    bkeys = []
    bcloses = []
    for i in range(len(closes)):
        if not bkeys or bkeys[-1] != bucket[i]:
            bkeys.append(bucket[i]); bcloses.append(closes[i])
        else:
            bcloses[-1] = closes[i]
    bcloses = np.array(bcloses)
    if len(bcloses) < ema_period + slope_lag + 1:
        return np.zeros(len(closes))
    bema = ema(bcloses, ema_period)
    bslope = np.zeros(len(bcloses))
    for k in range(slope_lag, len(bcloses)):
        bslope[k] = (bema[k]-bema[k-slope_lag]) / (atr[-1]+1e-9)
    # map bucket slope back to H1
    bmap = {bkeys[k]: bslope[k] for k in range(len(bkeys))}
    res = np.zeros(len(closes))
    for i in range(len(closes)):
        res[i] = bmap.get(bucket[i], 0.0)
    return res

htf4h = htf_ema_slope(4, 10, 3)
htf1d = htf_ema_slope(24, 10, 3)

# --- feature matrix ---
indices = sorted(labels_map.keys())
idxs = [i for i in indices if i >= WARMUP and i < len(closes)-HORIZON]
feature_names = [
    "dist_ema20", "ema5-ema20", "ema20-ema50", "ema20_slope5", "ema200_dist",
    "macd_hist", "hist_change", "rsi", "rsi_change3",
    "vol_ratio", "vol_change5", "ret1", "ret3", "ret5",
    "body", "upper_wick", "lower_wick", "dist_vwap", "trend_str",
    "htf4h_slope", "htf1d_slope",
    "efficiency10", "swing_hh10", "price_pct20", "bb_width20",
    "rsi_div", "consec_dir", "hour_sin", "hour_cos",
    "vol_ratio20", "ret_sign_consistency5",
]

def swing_count(i, lookback=10):
    # count higher highs in last lookback bars
    hh = 0
    for j in range(max(1,i-lookback+1), i+1):
        if highs[j] > highs[j-1]: hh += 1
    return hh / lookback

def efficiency_ratio(i, n=10):
    if i < n: return 0.0
    net = abs(closes[i]-closes[i-n])
    path = np.abs(np.diff(closes[i-n:i+1])).sum()
    return net/path if path > 0 else 0.0

def bb_width(i, n=20):
    if i < n: return 0.0
    w = closes[i-n+1:i+1]
    return w.std()/ (w.mean()+1e-9)

Xall = []
for i in idxs:
    a = atr[i] if atr[i] > 0 else 1e-9
    r5 = closes[i]-closes[i-5] if i>=5 else 0.0
    r5s = [np.sign(closes[j]-closes[j-1]) for j in range(max(1,i-4), i+1)]
    consistency = abs(sum(r5s))/len(r5s) if r5s else 0.0
    hour = (times[i] % 86400) // 3600
    f = [
        (closes[i]-ema20[i])/a,
        (ema5[i]-ema20[i])/a,
        (ema20[i]-ema50[i])/a,
        (ema20[i]-ema20[i-5])/a if i>=5 else 0.0,
        (closes[i]-ema200[i])/a,
        macd_hist[i],
        macd_hist[i]-macd_hist[i-1] if i>=1 else 0.0,
        rsi[i],
        rsi[i]-rsi[i-3] if i>=3 else 0.0,
        a/closes[i],
        (atr[i]-atr[i-5])/a if i>=5 else 0.0,
        (closes[i]-closes[i-1])/a,
        (closes[i]-closes[i-3])/a if i>=3 else 0.0,
        r5/a,
        (closes[i]-opens[i])/a,
        (highs[i]-max(opens[i],closes[i]))/a,
        (min(opens[i],closes[i])-lows[i])/a,
        (closes[i]-vwap[i])/a,
        abs(ema5[i]-ema20[i])/a,
        htf4h[i],
        htf1d[i],
        efficiency_ratio(i,10),
        swing_count(i,10),
        (closes[i]-lows[max(0,i-19):i+1].min())/(highs[max(0,i-19):i+1].max()-lows[max(0,i-19):i+1].min()+1e-9),
        bb_width(i,20),
        1.0 if (rsi[i] < rsi[i-1] and closes[i] > closes[i-1]) or (rsi[i] > rsi[i-1] and closes[i] < closes[i-1]) else 0.0,
        sum(1 for j in range(max(1,i-4), i+1) if closes[j] > closes[j-1]) - 2 if True else 0,
        math.sin(2*math.pi*hour/24), math.cos(2*math.pi*hour/24),
        volumes[i]/(volumes[max(0,i-19):i+1].mean()+1e-9),
        consistency,
    ]
    Xall.append(f)
X = np.array(Xall, dtype=float)
y = np.array([labels_map[i] for i in idxs])
print(f"Samples: {len(X)}  features: {X.shape[1]}")
print("Class balance:", Counter(y))

w1i = [i for i in idxs if i < 1560]
w2i = [i for i in idxs if 1560 <= i < 3060]
w3i = [i for i in idxs if i >= 3060]
idx_pos = {i:k for k,i in enumerate(idxs)}

def get_Xy(sub_idx):
    pos = [idx_pos[i] for i in sub_idx]
    return X[pos], y[pos]

w1ig = [i for i in w1i if i >= 500]
test_sets = [("W1", w1ig, range(WARMUP, 500)),
             ("W2", w2i, range(WARMUP, 1560)),
             ("W3", w3i, range(WARMUP, 3060))]

for model_name, model in [
    ("RandomForest", RandomForestClassifier(n_estimators=300, class_weight="balanced", random_state=42, n_jobs=-1)),
    ("GradientBoosting", GradientBoostingClassifier(n_estimators=200, max_depth=3, learning_rate=0.05, random_state=42)),
]:
    print(f"\n========== {model_name} ==========")
    for tname, test_idx_list, train_range in test_sets:
        train_idx_list = [i for i in idxs if i in set(train_range)]
        Xtr, ytr = get_Xy(train_idx_list)
        Xte, yte = get_Xy(test_idx_list)
        if len(Xtr) < 50 or len(Xte) < 50:
            print(f"  {tname}: insufficient data"); continue
        pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
        pipe.fit(Xtr, ytr)
        pred = pipe.predict(Xte)
        overall = (pred == yte).mean()
        print(f"  {tname} overall acc={overall:5.1%} (baseline {(Counter(yte).most_common(1)[0][1]/len(yte)):5.1%})")
        for cls in ["long", "short"]:
            m = pred == cls
            if m.sum() == 0:
                print(f"    {cls}: 0 predictions"); continue
            acc = (yte[m] == cls).sum()
            print(f"    {cls}: n_pred={m.sum():4d} accurate={acc:4d} precision={acc/m.sum():5.1%} (support {(yte==cls).sum()})")
    # --- probability threshold sweep (raise precision by taking only confident calls) ---
    print(f"  {model_name} confidence thresholds (out-of-sample W2/W3):")
    for tname, test_idx_list, train_range in test_sets[1:]:
        train_idx_list = [i for i in idxs if i in set(train_range)]
        Xtr, ytr = get_Xy(train_idx_list)
        Xte, yte = get_Xy(test_idx_list)
        pipe_t = Pipeline([("scaler", StandardScaler()), ("clf", model)])
        pipe_t.fit(Xtr, ytr)
        probs = pipe_t.predict_proba(Xte)
        classes = list(pipe_t.named_steps["clf"].classes_)
        for cls in ["long", "short"]:
            ci = classes.index(cls)
            for th in (0.4, 0.5, 0.6, 0.7):
                m = probs[:, ci] >= th
                if m.sum() < 10: continue
                prec = (yte[m] == cls).sum() / m.sum()
                print(f"    {tname} {cls} p>={th}: n={m.sum():4d} precision={prec:5.1%}")
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(X, y)
    imp = pipe.named_steps["clf"].feature_importances_
    order = np.argsort(imp)[::-1]
    print("  Top features (full data):")
    for k in order[:10]:
        print(f"    {feature_names[k]:20s} {imp[k]:.4f}")
