"""Tune confidence threshold and abstention for the v2 learned model.

Sweeps thresholds, reports precision and signals/month per walk-forward window.
Loads v2 features/labels from long_walkforward.py up to the model loop.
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
idx_pos = ns["idx_pos"]; get_Xy = ns["get_Xy"]; N = ns["N"]

# months in dataset from timestamps
times = ns["times"]
months_total = (times[-1]-times[0]) / (86400*30.44)
print(f"Data: {N} bars, span ~{months_total:.1f} months")

THRESHOLDS = [0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8]

for model_name, model in [("GradientBoosting", GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.05, random_state=42))]:
    print(f"\n========== {model_name} ==========")
    summary = {}  # th -> list of (prec, per_month, n)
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
        # window months from bar span
        w_months = (times[test_set[-1]] - times[test_set[0]]) / (86400*30.44)
        print(f"\n--- {wname} (test bars={len(test_set)}, ~{w_months:.1f} months) ---")
        print(f"{'th':>5s} {'dir':>5s} {'n':>5s} {'sig/mo':>7s} {'prec':>6s}")
        for th in THRESHOLDS:
            for cls in ["long", "short"]:
                ci = classes.index(cls)
                m = probs[:, ci] >= th
                n = int(m.sum())
                if n == 0: continue
                prec = float((yte[m] == cls).mean())
                per_mo = n / w_months if w_months > 0 else 0.0
                summary.setdefault(th, []).append((prec, per_mo, n, cls, wname))
                if th in (0.4, 0.5, 0.6, 0.7):
                    print(f"{th:5.2f} {cls:>5s} {n:5d} {per_mo:7.1f} {prec:6.1%}")

    # find thresholds meeting precision>=50% and signals/month>=10 consistently
    print("\n=== Thresholds meeting precision>=50% and >=10 signals/month ===")
    for th in THRESHOLDS:
        entries = summary.get(th, [])
        # group by direction
        for cls in ["long", "short"]:
            es = [e for e in entries if e[3] == cls]
            if len(es) < len(windows): continue
            ok_all = all(e[0] >= 0.50 and e[1] >= 10 for e in es)
            min_prec = min(e[0] for e in es)
            avg_prec = sum(e[0] for e in es)/len(es)
            min_per_mo = min(e[1] for e in es)
            print(f"  th={th:.2f} {cls:>5s}: min_prec={min_prec:5.1%} avg_prec={avg_prec:5.1%} "
                  f"min_sig/mo={min_per_mo:5.1f} all_windows_ok={ok_all}")
