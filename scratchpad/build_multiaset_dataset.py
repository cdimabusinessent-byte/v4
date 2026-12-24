from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys_path = str(ROOT)
import sys
sys.path.insert(0, sys_path)
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA_DIR = ROOT / "data" / "recorded" / "mt5_h1"
OUT = ROOT / "data" / "recorded" / "multiaset_h1.npz"

ASSET_CLASSES = ["crypto", "energy", "fx", "indices", "metals", "stocks"]
HORIZON = 5
ATR_THRESHOLD = 0.5


def atr_series(highs, lows, closes, period=14):
    n = len(closes)
    tr = np.zeros(n)
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    a = np.zeros(n)
    a[period - 1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


def main():
    files = sorted(DATA_DIR.glob("*.json"))
    print("files:", len(files))
    X_rows = []
    y_rows = []
    ac_rows = []
    sym_rows = []
    ts_rows = []
    counts = {c: 0 for c in ASSET_CLASSES}
    labels_total = {"long": 0, "short": 0, "flat": 0}
    for f in files:
        payload = json.loads(f.read_text())
        symbol = payload["symbol"]
        ac = payload["asset_class"]
        if ac not in ASSET_CLASSES:
            ac = "fx"
        bars = payload["bars"]
        if len(bars) < MIN_BARS + HORIZON + 5:
            continue
        times = [float(b[0]) for b in bars]
        opens = [float(b[1]) for b in bars]
        highs = [float(b[2]) for b in bars]
        lows = [float(b[3]) for b in bars]
        closes = [float(b[4]) for b in bars]
        volumes = [float(b[5]) for b in bars]
        n = len(closes)
        atr = atr_series(highs, lows, closes)
        matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
        onehot = [1.0 if c == ac else 0.0 for c in ASSET_CLASSES]
        for i in range(MIN_BARS - 1, n - HORIZON):
            if matrix[i] is None or atr[i] <= 0:
                continue
            fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
            label = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
            X_rows.append(list(matrix[i]) + onehot)
            y_rows.append(label)
            ac_rows.append(ac)
            sym_rows.append(symbol)
            ts_rows.append(times[i])
            counts[ac] += 1
            labels_total[label] += 1
    X = np.array(X_rows, dtype=float)
    y = np.array(y_rows)
    ac_arr = np.array(ac_rows)
    sym_arr = np.array(sym_rows)
    ts_arr = np.array(ts_rows, dtype=float)
    ext_names = list(FEATURE_NAMES) + [f"ac_{c}" for c in ASSET_CLASSES]
    np.savez_compressed(
        OUT,
        X=X,
        y=y,
        asset_class=ac_arr,
        symbol=sym_arr,
        timestamp=ts_arr,
        feature_names=np.array(ext_names),
        asset_classes=np.array(ASSET_CLASSES),
    )
    print("rows:", len(X))
    print("per asset class:", counts)
    print("labels:", labels_total)
    print("saved:", OUT)


if __name__ == "__main__":
    main()
