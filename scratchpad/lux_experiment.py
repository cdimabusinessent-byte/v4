"""Test LuxAlgo-style SMC features on 3y live EURUSDz H1 walk-forward.

Candidates: Fair Value Gaps, liquidity sweeps, market structure (BOS bias),
winning/losing swing distances, previous-day high/low sweeps, volume POC,
SuperTrend, ADX/DI, Stochastic, CCI. All computed causally.
"""

import json
import sys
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


def atr_series(h, l, c, period=14):
    n = len(c)
    tr = np.zeros(n); tr[0] = h[0] - l[0]
    for i in range(1, n):
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    a = np.zeros(n)
    if n >= period:
        a[period - 1] = tr[:period].mean()
        for i in range(period, n):
            a[i] = (a[i - 1] * (period - 1) + tr[i]) / period
    return a


def ema(vals, period):
    n = len(vals)
    out = [0.0] * n
    if n == 0:
        return out
    out[0] = float(vals[0])
    alpha = 2.0 / (period + 1)
    for i in range(1, n):
        out[i] = float(vals[i]) * alpha + out[i - 1] * (1 - alpha)
    return out


def wilder(values, period):
    n = len(values)
    out = [0.0] * n
    if n < period:
        return out
    out[period - 1] = sum(values[:period]) / period
    for i in range(period, n):
        out[i] = (out[i - 1] * (period - 1) + values[i]) / period
    return out


def compute_lux_features(times, opens, highs, lows, closes, volumes, atr):
    n = len(closes)
    feats = {}
    O = np.array(opens); H = np.array(highs); L = np.array(lows); C = np.array(closes); V = np.array(volumes)
    T = np.array(times)
    A = np.array(atr)
    eps = 1e-9

    # --- ADX / DI (14)
    plus_dm = np.zeros(n); minus_dm = np.zeros(n)
    for i in range(1, n):
        up = H[i] - H[i - 1]
        dn = L[i - 1] - L[i]
        plus_dm[i] = up if (up > dn and up > 0) else 0.0
        minus_dm[i] = dn if (dn > up and dn > 0) else 0.0
    tr = np.zeros(n); tr[0] = H[0] - L[0]
    for i in range(1, n):
        tr[i] = max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
    atr14 = wilder(tr.tolist(), 14)
    pdi = [100.0 * pd / (a + eps) if a > 0 else 0.0 for pd, a in zip(wilder(plus_dm.tolist(), 14), atr14)]
    mdi = [100.0 * md / (a + eps) if a > 0 else 0.0 for md, a in zip(wilder(minus_dm.tolist(), 14), atr14)]
    dx = [100.0 * abs(p - m) / (p + m + eps) for p, m in zip(pdi, mdi)]
    adx = wilder(dx, 14)
    feats["adx14"] = np.array(adx)
    feats["di_diff"] = np.array(pdi) - np.array(mdi)
    feats["di_plus"] = np.array(pdi)
    feats["di_minus"] = np.array(mdi)

    # --- Stochastic %K(14), %D(3)
    stoch_k = np.zeros(n); stoch_d = np.zeros(n)
    for i in range(n):
        lo = L[max(0, i - 13): i + 1].min()
        hi = H[max(0, i - 13): i + 1].max()
        stoch_k[i] = 100.0 * (C[i] - lo) / (hi - lo + eps)
    stoch_d = np.array([stoch_k[max(0, i - 2): i + 1].mean() for i in range(n)])
    feats["stoch_k"] = stoch_k
    feats["stoch_d"] = stoch_d

    # --- CCI(20)
    cci = np.zeros(n)
    tp = (H + L + C) / 3.0
    for i in range(n):
        s = max(0, i - 19)
        m = tp[s: i + 1].mean()
        md = np.abs(tp[s: i + 1] - m).mean()
        cci[i] = (tp[i] - m) / (0.015 * md + eps) if md > 0 else 0.0
    feats["cci20"] = cci

    # --- SuperTrend (ATR 10, mult 3)
    atr10 = np.array(wilder(tr.tolist(), 10))
    st_dir = np.zeros(n); st_dist = np.zeros(n)
    upper = 0.0; lower = 0.0; direction = 1.0
    for i in range(n):
        mid = (H[i] + L[i]) / 2.0
        up = mid + 3.0 * atr10[i]
        dn = mid - 3.0 * atr10[i]
        if i == 0 or atr10[i] <= 0:
            upper = up; lower = dn
        else:
            upper = min(up, upper) if C[i - 1] <= upper else up
            lower = max(dn, lower) if C[i - 1] >= lower else dn
            if C[i] > upper and direction < 0:
                direction = 1.0; lower = dn
            elif C[i] < lower and direction > 0:
                direction = -1.0; upper = up
        st_dir[i] = direction
        st_dist[i] = (C[i] - (lower if direction > 0 else upper)) / (A[i] + eps)
    feats["supertrend_dir"] = st_dir
    feats["supertrend_dist"] = st_dist

    # --- Swing structure (20-bar), BOS/CHoCH bias, distances, sweeps
    struct_bias = np.zeros(n); dist_swing_high = np.zeros(n); dist_swing_low = np.zeros(n)
    sweep_bull = np.zeros(n); sweep_bear = np.zeros(n)
    bias = 0.0
    for i in range(20, n):
        prior_high = H[i - 20: i].max()
        prior_low = L[i - 20: i].min()
        dist_swing_high[i] = (prior_high - C[i]) / (A[i] + eps)
        dist_swing_low[i] = (C[i] - prior_low) / (A[i] + eps)
        if C[i] > prior_high:
            bias = 1.0
        elif C[i] < prior_low:
            bias = -1.0
        struct_bias[i] = bias
        if L[i] < prior_low and C[i] > prior_low:
            sweep_bull[i] = 1.0
        if H[i] > prior_high and C[i] < prior_high:
            sweep_bear[i] = 1.0
    # Recent sweep flags (any in last 3 bars)
    sweep_bull_recent = np.array([sweep_bull[max(0, i - 2): i + 1].max() if i >= 20 else 0.0 for i in range(n)])
    sweep_bear_recent = np.array([sweep_bear[max(0, i - 2): i + 1].max() if i >= 20 else 0.0 for i in range(n)])
    feats["struct_bias"] = struct_bias
    feats["dist_swing_high"] = dist_swing_high
    feats["dist_swing_low"] = dist_swing_low
    feats["sweep_bull_recent"] = sweep_bull_recent
    feats["sweep_bear_recent"] = sweep_bear_recent

    # --- Fair Value Gaps: latest gap age and distance
    fvg_bull_age = np.full(n, 50.0); fvg_bear_age = np.full(n, 50.0)
    fvg_bull_dist = np.zeros(n); fvg_bear_dist = np.zeros(n)
    last_bull_top = None; last_bull_age = 999
    last_bear_bottom = None; last_bear_age = 999
    for i in range(2, n):
        # Bullish FVG: low[i] > high[i-2] and close[i-1] > high[i-2]
        if L[i] > H[i - 2] and C[i - 1] > H[i - 2]:
            last_bull_top = H[i - 2]
            last_bull_age = 0
        if H[i] < L[i - 2] and C[i - 1] < L[i - 2]:
            last_bear_bottom = L[i - 2]
            last_bear_age = 0
        if last_bull_top is not None:
            last_bull_age += 1
            fvg_bull_dist[i] = (C[i] - last_bull_top) / (A[i] + eps)
        if last_bear_bottom is not None:
            last_bear_age += 1
            fvg_bear_dist[i] = (last_bear_bottom - C[i]) / (A[i] + eps)
        fvg_bull_age[i] = min(last_bull_age, 50.0)
        fvg_bear_age[i] = min(last_bear_age, 50.0)
    feats["fvg_bull_age"] = fvg_bull_age
    feats["fvg_bear_age"] = fvg_bear_age
    feats["fvg_bull_dist"] = fvg_bull_dist
    feats["fvg_bear_dist"] = fvg_bear_dist

    # --- Previous-day high/low distances and sweeps
    days = (T // 86400).astype(int)
    day_highs = {}; day_lows = {}
    pdh_dist = np.zeros(n); pdl_dist = np.zeros(n)
    sweep_pdh = np.zeros(n); sweep_pdl = np.zeros(n)
    # Build completed-day high/low first (causal: only previous days)
    for i in range(n):
        d = int(days[i])
        day_highs[d] = max(day_highs.get(d, H[i]), H[i])
        day_lows[d] = min(day_lows.get(d, L[i]), L[i])
    prev_h = np.full(n, np.nan); prev_l = np.full(n, np.nan)
    for i in range(1, n):
        d = int(days[i])
        if d != int(days[i - 1]):
            prev_h[i:] = day_highs[int(days[i - 1])]
            prev_l[i:] = day_lows[int(days[i - 1])]
    for i in range(n):
        if not np.isnan(prev_h[i]):
            pdh_dist[i] = (prev_h[i] - C[i]) / (A[i] + eps)
            pdl_dist[i] = (C[i] - prev_l[i]) / (A[i] + eps)
            if H[i] > prev_h[i] and C[i] < prev_h[i]:
                sweep_pdh[i] = 1.0
            if L[i] < prev_l[i] and C[i] > prev_l[i]:
                sweep_pdl[i] = 1.0
    feats["pdh_dist"] = pdh_dist
    feats["pdl_dist"] = pdl_dist
    feats["sweep_pdh_recent"] = np.array([sweep_pdh[max(0, i - 2): i + 1].max() if not np.isnan(prev_h[i]) else 0.0 for i in range(n)])
    feats["sweep_pdl_recent"] = np.array([sweep_pdl[max(0, i - 2): i + 1].max() if not np.isnan(prev_h[i]) else 0.0 for i in range(n)])

    # --- Volume point of control over 50 bars (10 bins)
    poc_dist = np.zeros(n)
    tp_series = (H + L + C) / 3.0
    for i in range(50, n):
        s = i - 49
        lo = L[s: i + 1].min(); hi = H[s: i + 1].max()
        if hi <= lo:
            continue
        bins = np.clip(((tp_series[s: i + 1] - lo) / (hi - lo) * 10).astype(int), 0, 9)
        vol_bins = np.zeros(10)
        for b_idx, v in zip(bins, V[s: i + 1]):
            vol_bins[b_idx] += v
        best_bin = int(vol_bins.argmax())
        poc = lo + (best_bin + 0.5) / 10.0 * (hi - lo)
        poc_dist[i] = (C[i] - poc) / (A[i] + eps)
    feats["poc_dist"] = poc_dist

    # --- RSI-based momentum divergence already exists; add ROC and Gaussian?
    return feats


def main():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = [float(b[0]) for b in bars]
    opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    n = len(closes)
    atr = atr_series(highs, lows, closes)
    old_matrix = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
    lux = compute_lux_features(times, opens, highs, lows, closes, volumes, atr)
    lux_names = list(lux.keys())
    print("new Lux-style features:", lux_names, flush=True)

    idxs = [i for i in range(MIN_BARS - 1, n) if old_matrix[i] is not None]
    old_names = list(FEATURE_NAMES)
    all_names = old_names + lux_names
    old_X = np.array([old_matrix[i] for i in idxs], dtype=float)
    lux_X = np.array([[lux[k][i] for k in lux_names] for i in idxs], dtype=float)
    all_X = np.hstack([old_X, lux_X])

    labels = {}
    target_long = {}; target_short = {}
    for i in idxs:
        if i + HORIZON < n and atr[i] > 0:
            fwd = (closes[i + HORIZON] - closes[i]) / atr[i]
            labels[i] = "long" if fwd >= ATR_THRESHOLD else ("short" if fwd <= -ATR_THRESHOLD else "flat")
            target_long[i] = fwd >= ATR_THRESHOLD
            target_short[i] = fwd <= -ATR_THRESHOLD
    pos = {i: k for k, i in enumerate(idxs)}
    edges = [WARMUP + k * (n - WARMUP) // N_WINDOWS for k in range(N_WINDOWS + 1)]

    def run_feature_set(label, X, cols, th=0.45):
        preds = {}
        importances = np.zeros(len(cols))
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in idxs if lo <= i < hi and i in labels]
            train_set = [i for i in idxs if i < lo and i in labels]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in idxs if lo <= i < mid and i in labels]
                test_set = [i for i in idxs if mid <= i < hi and i in labels]
            Xtr = X[[pos[i] for i in train_set]][:, cols]
            ytr = np.array([labels[i] for i in train_set])
            Xte = X[[pos[i] for i in test_set]][:, cols]
            model = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            model.fit(Xtr, ytr)
            importances += model.feature_importances_
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            li = classes.index("long") if "long" in classes else None
            si = classes.index("short") if "short" in classes else None
            for row, k in enumerate(test_set):
                lp = float(proba[row][li]) if li is not None else 0.0
                sp = float(proba[row][si]) if si is not None else 0.0
                preds[k] = (lp, sp)
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if max(lp, sp) < th:
                continue
            d = "long" if lp >= sp else "short"
            scored += 1
            hits += int(target_long[i] if d == "long" else target_short[i])
            ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"{label:34s} long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)
        return preds, importances

    print("\n--- Walk-forward RF depth10 leaf30, threshold 0.45 ---")
    run_feature_set(f"current {len(old_names)} features", old_X, list(range(len(old_names))))
    run_feature_set(f"current + Lux {len(lux_names)}", all_X, list(range(len(all_names))))
    run_feature_set("Lux 21 only", lux_X, list(range(len(lux_names))))

    # Training-only importance-based pruning: select top K inside each window.
    print("\n--- Pruned feature sets (top-K chosen on training window only) ---")
    for K in (30, 50, 80):
        preds = {}
        for w in range(N_WINDOWS):
            lo, hi = edges[w], edges[w + 1]
            test_set = [i for i in idxs if lo <= i < hi and i in labels]
            train_set = [i for i in idxs if i < lo and i in labels]
            if len(train_set) < 200:
                mid = lo + (hi - lo) // 2
                train_set = [i for i in idxs if lo <= i < mid and i in labels]
                test_set = [i for i in idxs if mid <= i < hi and i in labels]
            Xtr_all = all_X[[pos[i] for i in train_set]]
            ytr = np.array([labels[i] for i in train_set])
            probe = RandomForestClassifier(n_estimators=150, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            probe.fit(Xtr_all, ytr)
            top = np.argsort(probe.feature_importances_)[::-1][:K]
            model = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
            model.fit(Xtr_all[:, top], ytr)
            Xte = all_X[[pos[i] for i in test_set]][:, top]
            proba = model.predict_proba(Xte)
            classes = [str(c) for c in model.classes_]
            li = classes.index("long") if "long" in classes else None
            si = classes.index("short") if "short" in classes else None
            for row, k in enumerate(test_set):
                preds[k] = (float(proba[row][li]) if li is not None else 0.0,
                            float(proba[row][si]) if si is not None else 0.0)
        ln = sn = hits = scored = 0
        for i, (lp, sp) in preds.items():
            if max(lp, sp) < 0.45:
                continue
            d = "long" if lp >= sp else "short"
            scored += 1; hits += int(target_long[i] if d == "long" else target_short[i])
            ln += int(d == "long"); sn += int(d == "short")
        acc = 100.0 * hits / scored if scored else 0.0
        print(f"combined top-{K:<2d} (training-only)     long={ln:5d} short={sn:5d} signals={scored:5d} acc={acc:5.1f}%", flush=True)

    # Print importances of Lux features from full fit for insight.
    full = RandomForestClassifier(n_estimators=200, max_depth=10, min_samples_leaf=30, random_state=42, n_jobs=-1)
    full.fit(all_X, np.array([labels[i] for i in idxs if i in labels]))
    # note X rows and labels align only if all idxs in labels; rebuild properly
    labeled_idx = [i for i in idxs if i in labels]
    Xfit = np.array([all_X[pos[i]] for i in labeled_idx])
    yfit = np.array([labels[i] for i in labeled_idx])
    full.fit(Xfit, yfit)
    imp = sorted(zip(full.feature_importances_, all_names), reverse=True)
    print("\nTop 25 features by importance (all data fit, insight only):")
    for v, name in imp[:25]:
        print(f"  {name:28s} {v:.4f}")


if __name__ == "__main__":
    main()
