"""Train and save the signal model on 3y live MT5 EURUSDz H1 bars.

Chosen after walk-forward tuning (see scratchpad/signal_tune*.py and
scratchpad/prune_final.py):
- Features: 44 causal features from feature_engineering.compute_feature_matrix.
  The 31 hour/day one-hot features were removed (redundant with cyclic time
  features): walk-forward went from 2,334 signals / 39.3% to 2,918 / 39.5%.
- Labels: H=5 bars, 0.5 ATR threshold (long/short/flat).
- Model: RandomForestClassifier depth 10, leaf 30.
- SignalEngine threshold: MIN_CONFIDENCE = 0.45.
"""

import json
import pickle
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
MODEL = ROOT / "artifacts" / "signal_model.pkl"
HORIZON = 5
ATR_THRESHOLD = 0.5


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n)
    tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(n)
    a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


def main():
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

    rows = []
    y = []
    for i in range(MIN_BARS - 1, n):
        if matrix[i] is None or i + HORIZON >= n or atr[i] <= 0:
            continue
        fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
        label = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
        rows.append(matrix[i])
        y.append(label)
    X = np.array(rows, dtype=float)
    print("training rows:", len(X), "labels:", {c: y.count(c) for c in ("long", "short", "flat")}, flush=True)

    model = RandomForestClassifier(
        n_estimators=300,
        max_depth=10,
        min_samples_leaf=30,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X, np.array(y))
    classes = [str(c) for c in model.classes_]
    bundle = {"model": model, "feature_names": list(FEATURE_NAMES), "classes": classes}
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with MODEL.open("wb") as handle:
        pickle.dump(bundle, handle)
    print("saved", MODEL, "classes:", classes, flush=True)


if __name__ == "__main__":
    main()
