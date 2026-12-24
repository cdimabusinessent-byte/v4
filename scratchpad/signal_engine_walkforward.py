"""Walk-forward evaluation of the tuned signal engine settings on 3y live data.

Model: RandomForest depth 10, leaf 30, trained on H=5 / 0.5 ATR labels with
44 causal features (31 redundant hour/day one-hot features removed).
Threshold: MIN_CONFIDENCE = 0.45.
"""

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import MIN_BARS, compute_feature_matrix
from app.domain.strategy.signal_engine import MIN_CONFIDENCE, SignalEngine, signal_candles_from_series

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
MODEL = ROOT / "artifacts" / "signal_model.pkl"
HORIZON = 5
ATR_THRESHOLD = 0.5
WARMUP = 60
N_WINDOWS = 4


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n); tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(n); a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = [float(b[0]) for b in bars]
opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
idxs = [i for i in range(MIN_BARS - 1, n) if matrix[i] is not None]
X = np.array([matrix[i] for i in idxs], dtype=float)
pos = {i: k for k, i in enumerate(idxs)}

labels = {}
for i in idxs:
    if i + HORIZON < n and atr[i] > 0:
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        labels[i] = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")

edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

print(f"Tuned settings: RF depth10 leaf30, MIN_CONFIDENCE={MIN_CONFIDENCE}")
print(f"Horizon={HORIZON}, threshold={ATR_THRESHOLD} ATR, {N_WINDOWS} walk-forward windows")

tot = {"long": 0, "short": 0, "flat": 0, "hit": 0, "scored": 0, "long_hit": 0, "long_n": 0, "short_hit": 0, "short_n": 0}
for w in range(N_WINDOWS):
    lo, hi = edges[w], edges[w + 1]
    test_set = [i for i in idxs if lo <= i < hi and i in labels]
    train_set = [i for i in idxs if i < lo and i in labels]
    if len(train_set) < 200:
        mid = lo + (hi - lo) // 2
        train_set = [i for i in idxs if lo <= i < mid and i in labels]
        test_set = [i for i in idxs if mid <= i < hi and i in labels]
    Xtr = X[[pos[i] for i in train_set]]
    ytr = np.array([labels[i] for i in train_set])
    Xte = X[[pos[i] for i in test_set]]
    model = RandomForestClassifier(n_estimators=300, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
    model.fit(Xtr, ytr)
    proba = model.predict_proba(Xte)
    classes = [str(c) for c in model.classes_]
    long_i = classes.index("long") if "long" in classes else None
    short_i = classes.index("short") if "short" in classes else None

    ln = sn = fn = hits = scored = 0
    lh = ln_s = sh = sn_s = 0
    for row, i in enumerate(test_set):
        lp = float(proba[row][long_i]) if long_i is not None else 0.0
        sp = float(proba[row][short_i]) if short_i is not None else 0.0
        conf = max(lp, sp)
        if conf < MIN_CONFIDENCE:
            fn += 1
            continue
        d = "long" if lp >= sp else "short"
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        ok = (fwd >= ATR_THRESHOLD) if d == "long" else (fwd <= -ATR_THRESHOLD)
        scored += 1
        hits += int(ok)
        if d == "long":
            ln += 1; ln_s += 1; lh += int(ok)
        else:
            sn += 1; sn_s += 1; sh += int(ok)
    acc = 100.0 * hits / scored if scored else 0.0
    print(
        f"Win{w + 1} bars {lo}-{hi}: long={ln} short={sn} flat={fn} "
        f"scored={scored} accurate={hits} accuracy={acc:.1f}% "
        f"(long {100.0*lh/max(1,ln_s):.1f}% n={ln_s}, short {100.0*sh/max(1,sn_s):.1f}% n={sn_s})",
        flush=True,
    )
    tot["long"] += ln; tot["short"] += sn; tot["flat"] += fn
    tot["hit"] += hits; tot["scored"] += scored
    tot["long_hit"] += lh; tot["long_n"] += ln_s
    tot["short_hit"] += sh; tot["short_n"] += sn_s

acc = 100.0 * tot["hit"] / tot["scored"] if tot["scored"] else 0.0
print(
    f"TOTAL: long={tot['long']} short={tot['short']} flat={tot['flat']} "
    f"scored={tot['scored']} accurate={tot['hit']} accuracy={acc:.1f}% "
    f"(long {100.0*tot['long_hit']/max(1,tot['long_n']):.1f}%, short {100.0*tot['short_hit']/max(1,tot['short_n']):.1f}%)"
)

# Verify the saved artifact loads and runs through SignalEngine.
engine = SignalEngine(model_path=str(MODEL))
print("\nSaved model loaded:", engine.is_loaded, "min_confidence:", engine.min_confidence)
counts = {"long": 0, "short": 0, "flat": 0}
for i in [MIN_BARS - 1, n // 2, n - 1]:
    candles = signal_candles_from_series(
        {
            "opens": opens[: i + 1], "highs": highs[: i + 1], "lows": lows[: i + 1],
            "closes": closes[: i + 1], "volumes": volumes[: i + 1], "timestamps": times[: i + 1],
        }
    )
    if candles is None:
        continue
    counts[engine.evaluate(candles).direction] += 1
print("SignalEngine spot sample (every 50th bar):", counts)
