"""Re-test walk-forward with session filters on short signals (v2 + th=0.5)."""
import json, math
from pathlib import Path
from collections import Counter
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
times = ns["times"]

model = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
th = 0.5

FILTERS = {
    "none": lambda h: True,
    "h12-18": lambda h: 12 <= h <= 18,
    "h11-18": lambda h: 11 <= h <= 18,
    "h5-18": lambda h: 5 <= h <= 18,
    "h7-21": lambda h: 7 <= h <= 21,
    "h4-13": lambda h: 4 <= h <= 13,
}

results = {fname: {} for fname in FILTERS}
for wname, test_set, lo, hi in windows:
    train_set = [i for i in idxs if i < lo]
    if len(train_set) < 200:
        mid = lo + (hi-lo)//2
        train_set = [i for i in idxs if lo <= i < mid]
        test_set = [i for i in idxs if mid <= i < hi]
        test_set = [i for i in test_set if i in set([w[1][0] for w in windows]) or True]
    Xtr, ytr = get_Xy(train_set); Xte, yte = get_Xy(test_set)
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(Xtr, ytr)
    probs = pipe.predict_proba(Xte)
    classes = list(pipe.named_steps["clf"].classes_)
    ci = classes.index("short")
    probs_s = probs[:, ci]
    hours = [(int(times[i] % 86400) // 3600) for i in test_set]
    w_months = (times[test_set[-1]] - times[test_set[0]]) / (86400*30.44)
    for fname, ffn in FILTERS.items():
        sel = [k for k in range(len(test_set)) if probs_s[k] >= th and ffn(hours[k])]
        if not sel:
            results[fname][wname] = (0, 0.0, 0.0)
            continue
        n = len(sel)
        prec = sum(1 for k in sel if yte[k] == "short") / n
        per_mo = n / w_months if w_months > 0 else 0
        results[fname][wname] = (n, prec, per_mo)

for fname in FILTERS:
    print(f"\n=== short filter: {fname} ===")
    for wname in [w[0] for w in windows]:
        n, prec, pm = results[fname].get(wname, (0,0,0))
        print(f"  {wname}: n={n:4d} prec={prec:5.1%} sig/mo={pm:5.1f}")
