"""Confirm h11-18 UTC session filter on long+short across datasets.

env: DATA_FILE, N_WINDOWS
"""
import json, math, os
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
idx_pos = ns["idx_pos"]; get_Xy = ns["get_Xy"]; times = ns["times"]

model = GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42)
th = 0.5
def in_session(i):
    h = int(times[i] % 86400) // 3600
    return 11 <= h <= 18

for wname, test_set, lo, hi in windows:
    # clean split for first window
    train_set = [i for i in idxs if i < lo]
    if len(train_set) < 200:
        mid = lo + (hi-lo)//2
        train_set = [i for i in idxs if lo <= i < mid]
        test_set = [i for i in idxs if mid <= i < hi]
    if len(test_set) < 50:
        continue
    Xtr, ytr = get_Xy(train_set); Xte, yte = get_Xy(test_set)
    pipe = Pipeline([("scaler", StandardScaler()), ("clf", model)])
    pipe.fit(Xtr, ytr)
    probs = pipe.predict_proba(Xte)
    classes = list(pipe.named_steps["clf"].classes_)
    w_months = (times[test_set[-1]] - times[test_set[0]]) / (86400*30.44)
    print(f"\n--- {wname} (test bars={len(test_set)}, ~{w_months:.1f} months) ---")
    for cls in ["long", "short"]:
        ci = classes.index(cls)
        ps = probs[:, ci]
        for label, use_filter in [("no filter", False), ("h11-18", True)]:
            sel = [k for k in range(len(test_set))
                   if ps[k] >= th and (not use_filter or in_session(test_set[k]))]
            if not sel:
                print(f"  {cls:5s} {label:9s}: n=0"); continue
            n = len(sel)
            prec = sum(1 for k in sel if yte[k] == cls) / n
            per_mo = n / w_months if w_months > 0 else 0
            print(f"  {cls:5s} {label:9s}: n={n:4d} prec={prec:5.1%} sig/mo={per_mo:5.1f}")
