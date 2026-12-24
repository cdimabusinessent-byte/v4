"""Segment the h11-18 session filter by volatility and trend regime.

Uses v2 features + GradientBoosting, th=0.5, walk-forward. Reports precision
and signals/month per regime segment (with and without session filter).
env: DATA_FILE, N_WINDOWS
"""
import json, math, os
from pathlib import Path
from collections import defaultdict
import numpy as np
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "scratchpad" / "long_walkforward.py").read_text()
top = src.split("for model_name, model in")[0]
ns = {"__file__": str(ROOT / "scratchpad" / "long_walkforward.py")}
exec(top, ns)

X = ns["X"]; y = ns["y"]; idxs = ns["idxs"]; windows = ns["windows"]
get_Xy = ns["get_Xy"]; times = ns["times"]; closes = ns["closes"]
atr = ns["atr"]; ema20 = ns["ema20"]; ema50 = ns["ema50"]
atr20 = ns.get("atr20")

model = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
th = 0.5

# collect all out-of-sample predictions across windows
rows = []  # (idx, yte, prob_long, prob_short)
total_months = 0.0
for wname, test_set, lo, hi in windows:
    train_set = [i for i in idxs if i < lo]
    if len(train_set) < 200:
        mid = lo + (hi-lo)//2
        train_set = [i for i in idxs if lo <= i < mid]
        test_set = [i for i in idxs if mid <= i < hi]
    if len(test_set) < 50: continue
    Xtr, ytr = get_Xy(train_set); Xte, yte = get_Xy(test_set)
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(Xtr, ytr)
    probs = pipe.predict_proba(Xte)
    classes = list(pipe.named_steps["clf"].classes_)
    pl = probs[:, classes.index("long")]; ps = probs[:, classes.index("short")]
    for k, i in enumerate(test_set):
        rows.append((i, yte[k], float(pl[k]), float(ps[k])))
    total_months += (times[test_set[-1]] - times[test_set[0]]) / (86400*30.44)

print(f"Data: {ns['DATA'].name}  out-of-sample rows={len(rows)}  months={total_months:.1f}")

def in_session(i):
    h = int(times[i] % 86400) // 3600
    return 11 <= h <= 18

def vol_regime(i):
    lo100 = max(0, i-99)
    w = atr[lo100:i+1]
    pct = float((w <= atr[i]).mean())
    if pct < 0.33: return "vol_low"
    if pct > 0.66: return "vol_high"
    return "vol_mid"

def trend_regime(i):
    diff = (ema20[i]-ema50[i]) / (atr[i]+1e-9)
    if diff > 0.3: return "trend_up"
    if diff < -0.3: return "trend_down"
    return "range"

def report(cls, use_filter):
    seg = defaultdict(lambda: [0, 0])  # segment -> [n, accurate]
    for (i, lab, pl, ps) in rows:
        p = pl if cls == "long" else ps
        if p < th: continue
        if use_filter and not in_session(i): continue
        for tag in (vol_regime(i), trend_regime(i)):
            seg[tag][0] += 1
            if lab == cls: seg[tag][1] += 1
    print(f"\n--- {cls} {'h11-18' if use_filter else 'no filter'} ---")
    print(f"{'segment':12s} {'n':>5s} {'sig/mo':>7s} {'prec':>6s}")
    for tag in ["vol_low", "vol_mid", "vol_high", "trend_up", "range", "trend_down"]:
        n, a = seg[tag]
        if n == 0:
            print(f"{tag:12s}     0"); continue
        print(f"{tag:12s} {n:5d} {n/total_months:7.1f} {a/n:6.1%}")

for cls in ["short", "long"]:
    report(cls, False)
    report(cls, True)
