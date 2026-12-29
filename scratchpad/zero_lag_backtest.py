"""Backtest of the AlgoAlpha "Zero Lag Trend Signals (MTF)" rules on Beacon data.

Rules copied from the Pine Script v5 source (length 70, multiplier 1.2):
- zlema = EMA(close + (close - close[lag]), length), lag = floor((length - 1) / 2)
- volatility = highest(ATR(length), length * 3) * mult
- trend = 1 on close crossover zlema + volatility, -1 on close crossunder zlema - volatility
- long entry = cross(close, zlema, up) while trend == 1 and trend[1] == 1
- short entry = cross(close, zlema, down) while trend == -1 and trend[-1] == -1
- MTF trend = the same rule on 5m, 15m, 1h, 4h, 1D (last completed bar only, causal)

Measured with the same label as SIGNAL_ENGINE_PLAN.md:
- forward move over H=5 bars, in ATR(14) units
- long accurate if move >= +0.5 ATR; short accurate if move <= -0.5 ATR

Usage: .venv/bin/python scratchpad/zero_lag_backtest.py   (or python3)
"""

from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LENGTH = 70
MULT = 1.2
LAG = (LENGTH - 1) // 2  # 34
HORIZON = 5
ATR_MULT_LABEL = 0.5


def load(name: str) -> dict:
    with (ROOT / "data" / "recorded" / f"{name}.json").open() as fh:
        raw = json.load(fh)
    bars = raw["bars"]
    return {
        "time": [int(b[0]) for b in bars],
        "open": [float(b[1]) for b in bars],
        "high": [float(b[2]) for b in bars],
        "low": [float(b[3]) for b in bars],
        "close": [float(b[4]) for b in bars],
    }


def ema(values: list[float], period: int) -> list[float]:
    out = [0.0] * len(values)
    if not values:
        return out
    alpha = 2.0 / (period + 1)
    # TradingView ta.ema seeds from the SMA of the first `period` values.
    seed = min(period, len(values))
    out[seed - 1] = sum(values[:seed]) / seed
    for i in range(seed, len(values)):
        out[i] = values[i] * alpha + out[i - 1] * (1 - alpha)
    for i in range(seed - 1):
        out[i] = out[seed - 1]
    return out


def rma(values: list[float], period: int) -> list[float]:
    """Wilder smoothing (Pine ta.atr / ta.rma)."""
    out = [0.0] * len(values)
    if not values:
        return out
    seed = min(period, len(values))
    out[seed - 1] = sum(values[:seed]) / seed
    for i in range(seed, len(values)):
        out[i] = (out[i - 1] * (period - 1) + values[i]) / period
    for i in range(seed - 1):
        out[i] = out[seed - 1]
    return out


def true_range(data: dict) -> list[float]:
    h, l, c = data["high"], data["low"], data["close"]
    out = [0.0] * len(c)
    out[0] = h[0] - l[0]
    for i in range(1, len(c)):
        out[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    return out


def rolling_max(values: list[float], window: int) -> list[float]:
    out = [0.0] * len(values)
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        out[i] = max(values[lo : i + 1])
    return out


def script(data: dict, initial: int = 0) -> dict:
    """Compute zlema, band, trend, entry arrows. Causal, one pass per bar.

    initial=0 matches the original script (trend starts at 0).
    initial=-1 matches the modified script (var trend = -1).
    """
    c = data["close"]
    atr = rma(true_range(data), LENGTH)
    vol = [v * MULT for v in rolling_max(atr, LENGTH * 3)]
    de_lagged = [c[i] + (c[i] - c[i - LAG] if i >= LAG else 0.0) for i in range(len(c))]
    zlema = ema(de_lagged, LENGTH)

    trend = [initial] * len(c)
    state = initial
    long_entry = [False] * len(c)
    short_entry = [False] * len(c)
    for i in range(1, len(c)):
        upper = zlema[i] + vol[i]
        lower = zlema[i] - vol[i]
        pu = zlema[i - 1] + vol[i - 1]
        pl = zlema[i - 1] - vol[i - 1]
        if c[i - 1] <= pu and c[i] > upper:
            state = 1
        if c[i - 1] >= pl and c[i] < lower:
            state = -1
        trend[i] = state

    for i in range(1, len(c)):
        # ta.crossover(close, zlema)
        if c[i - 1] <= zlema[i - 1] and c[i] > zlema[i] and trend[i] == 1 and trend[i - 1] == 1:
            long_entry[i] = True
        if c[i - 1] >= zlema[i - 1] and c[i] < zlema[i] and trend[i] == -1 and trend[i - 1] == -1:
            short_entry[i] = True
    return {
        "zlema": zlema,
        "vol": vol,
        "trend": trend,
        "long_entry": long_entry,
        "short_entry": short_entry,
        "atr14": rma(true_range(data), 14),
    }


def labels(data: dict, atr14: list[float]) -> list[tuple[bool, bool, float]]:
    """(long_ok, short_ok, forward move in ATR) per bar; last HORIZON bars are None-like."""
    c = data["close"]
    out = []
    for i in range(len(c)):
        if i + HORIZON >= len(c) or atr14[i] <= 0:
            out.append((False, False, 0.0))
            continue
        move = (c[i + HORIZON] - c[i]) / atr14[i]
        out.append((move >= ATR_MULT_LABEL, move <= -ATR_MULT_LABEL, move))
    return out


def score(signals: list[bool], lab: list[tuple[bool, bool, float]], side: str, start: int, end: int) -> dict:
    n = hit = 0
    moves = []
    for i in range(start, end):
        if signals[i]:
            n += 1
            ok = lab[i][0] if side == "long" else lab[i][1]
            hit += ok
            moves.append(lab[i][2])
    return {
        "n": n,
        "hit": hit,
        "prec": (hit / n) if n else float("nan"),
        "move": (sum(moves) / len(moves)) if moves else float("nan"),
    }


def base_rate(lab, dirn: str, start: int, end: int) -> float:
    rows = [lab[i] for i in range(start, end)]
    idx = 0 if dirn == "long" else 1
    return sum(1 for r in rows if r[idx]) / len(rows) if rows else float("nan")


def windows(n: int, start: int, k: int = 4) -> list[tuple[int, int]]:
    size = (n - start) // k
    return [(start + j * size, start + (j + 1) * size if j < k - 1 else n) for j in range(k)]


def report(name: str, data: dict, initial: int = 0) -> None:
    sig = script(data, initial)
    lab = labels(data, sig["atr14"])
    n = len(data["close"])
    start = LENGTH * 3 + LENGTH  # 280 bars: full band history before the first bar
    print(f"\n=== {name} (initial trend {initial}): {n} bars, evaluated from bar {start} ({n - start} bars) ===")
    print("Trend state bars:", {s: sig["trend"][start:].count(s) for s in (-1, 0, 1)})
    flips = sum(1 for i in range(start + 1, n) if sig["trend"][i] != sig["trend"][i - 1])
    print(f"Trend flips: {flips} ({flips / max(1, n - start) * 1000:.2f} per 1,000 bars)")
    for side, key in (("long", "long_entry"), ("short", "short_entry")):
        s = score(sig[key], lab, side, start, n)
        base = base_rate(lab, side, start, n)
        print(
            f"{key}: n={s['n']} hit={s['hit']} prec={s['prec']*100:.1f}% base={base*100:.1f}% "
            f"mean_move={s['move']:+.3f} ATR"
        )
    for side in ("long", "short"):
        print(f"\n  {side} entry by window (5-bar, 0.5 ATR):")
        for j, (a, b) in enumerate(windows(n, start), 1):
            s = score(sig[f"{side}_entry"], lab, side, a, b)
            base = base_rate(lab, side, a, b)
            print(f"    W{j}: n={s['n']} prec={s['prec']*100:.1f}% base={base*100:.1f}%")
    # Every bar in the trend state, not only the arrow bars.
    for side, state in (("long", 1), ("short", -1)):
        sig_state = [sig["trend"][i] == state for i in range(n)]
        s = score(sig_state, lab, side, start, n)
        base = base_rate(lab, side, start, n)
        print(
            f"trend=={state:d} bars (all): n={s['n']} prec={s['prec']*100:.1f}% base={base*100:.1f}% "
            f"mean_move={s['move']:+.3f} ATR"
        )


def mtf_consensus(name: str, initial: int = 0) -> None:
    """Consensus of the script's trend on 1h, 4h, 1d (3 TFs) and all 5 TFs (overlap)."""
    d1h = load(name)
    sig1h = script(d1h, initial)
    lab = labels(d1h, sig1h["atr14"])
    tfs = {"1h": (name, 3600), "4h": (f"{name.split('_')[0]}_4h", 14400), "1d": (f"{name.split('_')[0]}_1d", 86400)}
    states = {}
    for key, (fname, period) in tfs.items():
        d = load(fname)
        s = script(d, initial)
        states[key] = (d["time"], s["trend"], period)
    n = len(d1h["close"])
    start = LENGTH * 3 + LENGTH

    def state_at(key: str, t_close: int) -> int:
        times, trend, period = states[key]
        # last HTF bar that has fully closed at or before t_close
        lo, hi = 0, len(times)
        while lo < hi:
            mid = (lo + hi) // 2
            if times[mid] + period <= t_close:
                lo = mid + 1
            else:
                hi = mid
        return trend[lo - 1] if lo > 0 else 0

    idx = list(range(start, n - HORIZON))
    counts = {}
    for i in idx:
        t = d1h["time"][i] + 3600
        c = [state_at(k, t) for k in ("1h", "4h", "1d")]
        counts[i] = c
    print(f"\n=== MTF consensus on {name} (1h, 4h, 1d closed bars; {len(idx)} bars) ===")
    # Agreement score: sum of states (+1 bull, -1 bear, 0 none) over 3 TFs.
    for label, pred in (
        ("long arrows", sig1h["long_entry"]),
        ("short arrows", sig1h["short_entry"]),
    ):
        side = "long" if label.startswith("long") else "short"
        print(f"  {label}:")
        groups = {}
        for i in idx:
            if not pred[i]:
                continue
            agree = sum(1 for x in counts[i] if x == (1 if side == "long" else -1))
            past = sum(1 for x in counts[i] if x != 0)
            groups.setdefault(agree, [0, 0])
            groups[agree][0] += 1
            groups[agree][1] += lab[i][0 if side == "long" else 1]
        for k in sorted(groups):
            n_, h_ = groups[k]
            print(f"    {k} of 3 TFs agree: n={n_} prec={h_/n_*100:.1f}%" if n_ else "")
        # Gate: require >= 2 of 3 agree (and no opposite? show both)
        for need in (2, 3):
            n_ = h_ = 0
            for i in idx:
                if not pred[i]:
                    continue
                agree = sum(1 for x in counts[i] if x == (1 if side == "long" else -1))
                oppose = sum(1 for x in counts[i] if x == (-1 if side == "long" else 1))
                if agree >= need and oppose == 0:
                    n_ += 1
                    h_ += lab[i][0 if side == "long" else 1]
            if n_:
                print(f"    gate >= {need}/3 agree and 0 oppose: n={n_} prec={h_/n_*100:.1f}%")
    # Full 5-TF consensus on the common overlap with 5m data.
    try:
        d5m = load(f"{name.split('_')[0]}_5m")
        s5m = script(d5m, initial)
    except FileNotFoundError:
        return
    states5 = dict(states)
    states5["5m"] = (d5m["time"], s5m["trend"], 300)
    states5["15m"] = (load(f"{name.split('_')[0]}_15m")["time"], script(load(f"{name.split('_')[0]}_15m"), initial)["trend"], 900)
    first = max(d5m["time"][0], states5["15m"][0][0])
    rows = [i for i in idx if d1h["time"][i] >= first]
    print(f"  All 5 TFs (5m/15m/1h/4h/1d) on overlap: {len(rows)} bars")
    for label, pred in (("long arrows", sig1h["long_entry"]), ("short arrows", sig1h["short_entry"])):
        side = "long" if label.startswith("long") else "short"
        sign = 1 if side == "long" else -1
        groups = {}
        for i in rows:
            if not pred[i]:
                continue
            t = d1h["time"][i] + 3600
            c = [state_at5(states5[k], t) for k in ("5m", "15m", "1h", "4h", "1d")]
            agree = sum(1 for x in c if x == sign)
            oppose = sum(1 for x in c if x == -sign)
            key = f"{agree}/5 agree, {oppose} oppose"
            groups.setdefault(key, [0, 0])
            groups[key][0] += 1
            groups[key][1] += lab[i][0 if side == "long" else 1]
        for key in sorted(groups):
            n_, h_ = groups[key]
            print(f"    {label} {key}: n={n_} prec={h_/n_*100:.1f}%")


def state_at5(state, t_close: int) -> int:
    times, trend, period = state
    lo, hi = 0, len(times)
    while lo < hi:
        mid = (lo + hi) // 2
        if times[mid] + period <= t_close:
            lo = mid + 1
        else:
            hi = mid
    return trend[lo - 1] if lo > 0 else 0


if __name__ == "__main__":
    import sys

    initial = -1 if "-1" in sys.argv else 0
    report("eurusdz_1h", load("eurusdz_1h"), initial)
    report("gbpusdz_1h", load("gbpusdz_1h"), initial)
    mtf_consensus("eurusdz_1h", initial)
