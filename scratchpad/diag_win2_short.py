"""Diagnose Win2 short precision and test a fix."""
import json, math
from pathlib import Path
from collections import Counter, defaultdict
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
idx_pos = ns["idx_pos"]; get_Xy = ns["get_Xy"]
times = ns["times"]; closes = ns["closes"]; atr = ns["atr"]; ema20 = ns["ema20"]; ema50 = ns["ema50"]

model = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)

# Win2 = windows[1]
wname, test_set, lo, hi = windows[1]
train_set = [i for i in idxs if i < lo]
Xtr, ytr = get_Xy(train_set); Xte, yte = get_Xy(test_set)
pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
pipe.fit(Xtr, ytr)
probs = pipe.predict_proba(Xte)
classes = list(pipe.named_steps["clf"].classes_)
ci_short = classes.index("short")

# baseline label distribution in Win2
print("Win2 test bars:", len(test_set))
print("Win2 label distribution:", Counter(yte))

# short signals at th 0.5
th = 0.5
m = probs[:, ci_short] >= th
sel_idx = [test_set[k] for k in range(len(test_set)) if m[k]]
sel_y = yte[m]
print(f"\nShort signals at th={th}: n={len(sel_idx)}, precision={(sel_y=='short').mean():.1%}")
print("Label of short signals:", Counter(sel_y))

# where are the false shorts? look at hour, atr, trend context
hour = [(int(times[i] % 86400) // 3600) for i in sel_idx]
trend_up = [ema20[i] > ema50[i] for i in sel_idx]
atr_rel = [atr[i]/closes[i] for i in sel_idx]
ret20 = [(closes[i]-closes[i-20])/atr[i] if i>=20 else 0 for i in sel_idx]

def prec_by(keyfn):
    groups = defaultdict(lambda: [0,0])
    for k in range(len(sel_idx)):
        key = keyfn(k)
        groups[key][0] += 1
        if sel_y[k] == "short": groups[key][1] += 1
    return {k: (v[0], v[1]/v[0]) for k,v in sorted(groups.items())}

print("\nPrecision by hour of day (UTC):")
for h,(n,p) in prec_by(lambda k: hour[k]).items():
    print(f"  h={h:2d}: n={n:3d} prec={p:.1%}")

print("\nPrecision by trend context (ema20>ema50):")
for h,(n,p) in prec_by(lambda k: trend_up[k]).items():
    print(f"  up={h}: n={n:3d} prec={p:.1%}")

# check base rate of short label by hour/context in Win2
print("\nBase short-label rate in Win2 by trend context:")
for up in (True, False):
    labs = [yte[k] for k in range(len(test_set)) if (ema20[test_set[k]]>ema50[test_set[k]])==up]
    if labs:
        print(f"  ema20>ema50={up}: n={len(labs)} short_rate={sum(1 for l in labs if l=='short')/len(labs):.1%}")

# price movement in Win2
print("\nWin2 price change:", closes[test_set[-1]]-closes[test_set[0]],
      f"({(closes[test_set[-1]]/closes[test_set[0]]-1)*100:.2f}%)")

# Test filters on short signals: require down trend, or specific hours
print("\n--- Filter tests on Win2 short signals (th=0.5) ---")
for name, fn in [
    ("require ema20<ema50", lambda k: not trend_up[k]),
    ("require hour in 7-21", lambda k: 7 <= hour[k] <= 21),
    ("require hour in 12-18", lambda k: 12 <= hour[k] <= 18),
    ("require hour in 0-6", lambda k: hour[k] <= 6),
    ("require ret20<0", lambda k: ret20[k] < 0),
]:
    kept = [k for k in range(len(sel_idx)) if fn(k)]
    if not kept:
        print(f"  {name}: 0 signals"); continue
    n = len(kept)
    p = sum(1 for k in kept if sel_y[k]=="short")/n
    print(f"  {name}: n={n:3d} prec={p:.1%}")
