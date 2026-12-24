"""Scan feature predictive edge on 3y live EURUSDz H1 (5-bar, 0.5 ATR target)."""

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
H = 5
TH = 0.5


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n); tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i]-l[i], abs(h[i]-c[i-1]), abs(l[i]-c[i-1]))
    a = np.zeros(n); a[period-1] = tr[:period].mean()
    for i in range(period, n):
        a[i] = (a[i-1]*(period-1)+tr[i])/period
    return a


payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([float(b[0]) for b in bars])
opens = np.array([float(b[1]) for b in bars]); highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars]); closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars])
n = len(closes)
atr = atr_series(highs, lows, closes)
matrix = compute_feature_matrix(opens.tolist(), highs.tolist(), lows.tolist(), closes.tolist(), volumes.tolist(), times.tolist())

rows = []
y_long = []
y_short = []
fwd_all = []
for i in range(MIN_BARS - 1, n - H):
    if matrix[i] is None or atr[i] <= 0:
        continue
    fwd = (closes[i + H] - closes[i]) / atr[i]
    rows.append(matrix[i])
    fwd_all.append(fwd)
    y_long.append(fwd >= TH)
    y_short.append(fwd <= -TH)
X = np.array(rows)
fwd_all = np.array(fwd_all)
y_long = np.array(y_long); y_short = np.array(y_short)
print("rows:", len(X), "P(long label)=", y_long.mean(), "P(short label)=", y_short.mean())
print("fwd mean:", fwd_all.mean(), "std:", fwd_all.std())

# Correlation of each feature with signed forward return in ATR units.
corrs = []
for k, name in enumerate(FEATURE_NAMES):
    col = X[:, k]
    if col.std() == 0:
        continue
    corrs.append((abs(np.corrcoef(col, fwd_all)[0, 1]), np.corrcoef(col, fwd_all)[0, 1], name, col))
corrs.sort(reverse=True)
print("\nTop feature correlations with signed 5-bar forward return (ATR):")
for _, c, name, _ in corrs[:20]:
    print(f"  {name:28s} {c:+.4f}")

# Simple threshold rules: top/bottom decile of feature -> long/short accuracy.
print("\nBest single-feature decile rules (signals >= 300):")
results = []
for _, c, name, col in corrs[:60]:
    q10, q90 = np.quantile(col, [0.1, 0.9])
    for side, mask, direction in (("low", col <= q10, "long" if c > 0 else "short"), ("high", col >= q90, "long" if c > 0 else "short")):
        sel = y_long if direction == "long" else y_short
        sig = int(mask.sum())
        if sig < 300:
            continue
        acc = sel[mask].mean()
        results.append((acc, sig, name, side, direction))
results.sort(reverse=True)
for acc, sig, name, side, direction in results[:20]:
    print(f"  {name:28s} {side:4s} -> {direction:5s} n={sig:5d} acc={acc:5.1%}")

# Conditional edge by hour-of-day (causal time features).
hours = X[:, FEATURE_NAMES.index("hour_num")].astype(int)
print("\nPer-hour label base rates (long/short):")
for h in range(24):
    m = hours == h
    if m.sum():
        print(f"  hour {h:02d}: n={m.sum():5d} long={y_long[m].mean():5.1%} short={y_short[m].mean():5.1%}")

# In-sample learnable accuracy with HistGB on all data (upper bound reference).
from sklearn.ensemble import HistGradientBoostingClassifier
from collections import Counter
labels = np.where(y_long, "long", np.where(y_short, "short", "flat"))
split = int(len(X) * 0.7)
clf = HistGradientBoostingClassifier(max_iter=150, max_depth=3, learning_rate=0.05, random_state=42)
clf.fit(X[:split], labels[:split])
proba = clf.predict_proba(X[split:])
classes = [str(c) for c in clf.classes_]
lp = proba[:, classes.index("long")] if "long" in classes else np.zeros(len(proba))
sp = proba[:, classes.index("short")] if "short" in classes else np.zeros(len(proba))
print("\nIn-sample-ish last 30% directional accuracy by threshold (HistGB on 70% train):")
for th in (0.40, 0.45, 0.50, 0.55, 0.60):
    d = np.where(lp >= sp, "long", "short")
    conf = np.maximum(lp, sp)
    mask = conf >= th
    if mask.sum() == 0:
        continue
    correct = np.where(d[mask] == "long", y_long[split:][mask], y_short[split:][mask])
    print(f"  th={th:.2f} n={mask.sum():5d} acc={correct.mean():5.1%}")
