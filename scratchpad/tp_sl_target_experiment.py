"""Walk-forward test: cost-aware TP-before-SL target vs 5-bar / 0.5 ATR target.

Same 44 causal features and same RandomForest setup as the signal engine.
Cost model: one round-trip spread cost is taken from both directions. For a
long trade P&L = exit_bid - entry_bid - spread, so the TP bid level is
entry + TP*ATR + spread and the SL bid level is entry - SL*ATR + spread.
The short side mirrors this. If TP and SL touch in the same bar, SL wins.
Spread of 1 bp is used for the main test because recorded broker spread is
zero on most bars (non-zero median is 0.86 bp). An 8 bp sensitivity run uses
the project's combined spread+slippage convention.
"""

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
WARMUP = 60
N_WINDOWS = 4
HORIZON = 5
ATR_THRESHOLD = 0.5
MAX_HOLD = 24
THRESHOLDS = (0.45, 0.50, 0.55)


def atr_series(highs, lows, closes, period=14):
    n = len(closes)
    tr = [0.0] * n
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    out = [0.0] * n
    if n >= period:
        out[period - 1] = sum(tr[:period]) / period
        for i in range(period, n):
            out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = [float(b[0]) for b in bars]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
n = len(closes)
atr = atr_series(highs, lows, closes)

matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
# Restrict to the same rows for every target: enough future bars for the
# 24-bar barrier horizon and the 5-bar baseline.
idxs = [i for i in range(MIN_BARS - 1, n - MAX_HOLD) if matrix[i] is not None]
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}
print(f"rows={len(idxs)} features={X.shape[1]} bars={n}", flush=True)


def baseline_label(i):
    fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
    if fwd >= ATR_THRESHOLD:
        return "long"
    if fwd <= -ATR_THRESHOLD:
        return "short"
    return "flat"


def barrier_label(i, tp_atr, sl_atr, hold, cost_bps):
    a = atr[i]
    if a <= 0:
        return "flat"
    cost = closes[i] * cost_bps / 10000.0
    long_tp = closes[i] + tp_atr * a + cost
    long_sl = closes[i] - sl_atr * a + cost
    short_tp = closes[i] - tp_atr * a - cost
    short_sl = closes[i] + sl_atr * a - cost
    long_win = False
    short_win = False
    end = min(n, i + hold + 1)
    for j in range(i + 1, end):
        # Conservative tie: stop-loss wins when both levels touch in one bar.
        if lows[j] <= long_sl:
            break
        if highs[j] >= long_tp:
            long_win = True
            break
    for j in range(i + 1, end):
        if highs[j] >= short_sl:
            break
        if lows[j] <= short_tp:
            short_win = True
            break
    if long_win and not short_win:
        return "long"
    if short_win and not long_win:
        return "short"
    return "flat"


VARIANTS = [
    ("current_5bar_0.5atr", "baseline", dict()),
    ("tp0.5_sl0.5_h5_cost1bp", "barrier", dict(tp_atr=0.5, sl_atr=0.5, hold=5, cost_bps=1.0)),
    ("tp1.0_sl1.0_h24_cost1bp", "barrier", dict(tp_atr=1.0, sl_atr=1.0, hold=24, cost_bps=1.0)),
    ("tp1.0_sl0.5_h24_cost1bp", "barrier", dict(tp_atr=1.0, sl_atr=0.5, hold=24, cost_bps=1.0)),
    ("tp1.5_sl0.5_h24_cost1bp", "barrier", dict(tp_atr=1.5, sl_atr=0.5, hold=24, cost_bps=1.0)),
    ("tp1.0_sl1.0_h24_cost8bp", "barrier", dict(tp_atr=1.0, sl_atr=1.0, hold=24, cost_bps=8.0)),
]

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]
all_results = {}

for name, kind, params in VARIANTS:
    if kind == "baseline":
        labels = {i: baseline_label(i) for i in idxs}
    else:
        labels = {i: barrier_label(i, **params) for i in idxs}
    counts = Counter(labels.values())
    total_eval = len(labels)
    random_acc = 100.0 * (counts["long"] + counts["short"]) / (2.0 * total_eval)
    always_long = 100.0 * counts["long"] / total_eval
    always_short = 100.0 * counts["short"] / total_eval
    print(f"\n=== {name} === labels={dict(counts)} random_dir={random_acc:.2f}% always_long={always_long:.2f}% always_short={always_short:.2f}%", flush=True)

    preds = {}
    window_of = {}
    for w in range(N_WINDOWS):
        lo, hi = edges[w], edges[w + 1]
        test_set = [i for i in idxs if lo <= i < hi]
        train_set = [i for i in idxs if i < lo]
        if len(train_set) < 200:
            mid = lo + (hi - lo) // 2
            train_set = [i for i in idxs if lo <= i < mid]
            test_set = [i for i in idxs if mid <= i < hi]
        model = RandomForestClassifier(
            n_estimators=300, max_depth=10, min_samples_leaf=30,
            random_state=42, n_jobs=-1,
        )
        model.fit(X[[pos[i] for i in train_set]], np.array([labels[i] for i in train_set]))
        proba = model.predict_proba(X[[pos[i] for i in test_set]])
        classes = [str(c) for c in model.classes_]
        li = classes.index("long") if "long" in classes else None
        si = classes.index("short") if "short" in classes else None
        for row, k in enumerate(test_set):
            preds[k] = (
                float(proba[row][li]) if li is not None else 0.0,
                float(proba[row][si]) if si is not None else 0.0,
            )
            window_of[k] = w

    variant_result = {
        "kind": kind, "params": params, "label_counts": dict(counts),
        "random_direction_accuracy_pct": random_acc,
        "always_long_pct": always_long, "always_short_pct": always_short,
        "thresholds": {},
    }
    for th in THRESHOLDS:
        tot = [0, 0, 0, 0]  # long, short, signals, accurate
        win_rows = []
        for w in range(N_WINDOWS):
            ln = sn = hits = scored = 0
            for i, (lp, sp) in preds.items():
                if window_of[i] != w or max(lp, sp) < th:
                    continue
                d = "long" if lp >= sp else "short"
                ok = labels[i] == d
                scored += 1
                hits += int(ok)
                ln += int(d == "long")
                sn += int(d == "short")
            acc = 100.0 * hits / scored if scored else 0.0
            win_rows.append((ln, sn, scored, hits, acc))
            print(f"  th={th:.2f} Win{w + 1}: long={ln} short={sn} signals={scored} accurate={hits} acc={acc:.1f}%", flush=True)
            tot[0] += ln; tot[1] += sn; tot[2] += scored; tot[3] += hits
        acc = 100.0 * tot[3] / tot[2] if tot[2] else 0.0
        edge = acc - random_acc
        print(f"  th={th:.2f} TOTAL: long={tot[0]} short={tot[1]} signals={tot[2]} accurate={tot[3]} acc={acc:.2f}% edge_vs_random={edge:+.2f}pp", flush=True)
        variant_result["thresholds"][f"{th:.2f}"] = {
            "long": tot[0], "short": tot[1], "signals": tot[2], "accurate": tot[3],
            "accuracy_pct": acc, "edge_vs_random_pp": edge, "windows": win_rows,
        }
    all_results[name] = variant_result

out = ROOT / "scratchpad" / "tp_sl_target_results.json"
out.write_text(json.dumps(all_results, indent=2))
print("\nsaved", out, flush=True)
