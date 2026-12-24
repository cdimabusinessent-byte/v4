"""Measure prior-session (prior-day) levels for pivot-breakout.

Baseline: the current pivot-breakout module (confirmed 15/15 pivots, candle
anatomy, false-break guard, structural stop with 2 ATR cap).
Candidate: when the pivot path returns HOLD, the same anatomy and false-break
rules are checked against the prior UTC day's high and low (PDH/PDL). Stops
sit beyond the 5-bar swing or the rejected level, under the same structural
guard and 2 ATR cap.

Data: 21,000 EURUSDz H1 bars sorted chronologically. Forward return is the
fixed 24-bar close-to-close change; cost is 8 bp per trade. Windows by entry
bar: W2 oldest, W1 middle, W0 recent.
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.domain.strategy.modules.pivot_breakout as pb
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _build_signal, _build_structural_signal, _false_break

BARS = sorted(
    json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text()),
    key=lambda b: b[0],
)
H = 24
COST = 0.08
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]
WINDOW = 140
SWING_BARS = 5


def make_context(sl):
    closes = [b[4] for b in sl]
    highs = [b[2] for b in sl]
    lows = [b[3] for b in sl]
    return StrategyContext(
        closes=closes,
        highs=highs,
        lows=lows,
        volumes=[b[5] for b in sl],
        timeframe="1h",
        atr_pct=_atr_pct(highs, lows, closes),
        price=closes[-1],
        opens=[b[1] for b in sl],
    )


def session_levels_by_bar():
    """Map each bar index to (PDH, PDL) of the latest earlier UTC day with bars."""
    day_hl = {}
    for bar in BARS:
        day = int(bar[0] // 86400)
        hi, lo = day_hl.get(day, (bar[2], bar[3]))
        day_hl[day] = (max(hi, bar[2]), min(lo, bar[3]))
    days = sorted(day_hl)
    prev_day = {}
    for earlier, later in zip(days, days[1:]):
        prev_day[later] = earlier
    result = []
    for bar in BARS:
        day = int(bar[0] // 86400)
        pd = prev_day.get(day)
        result.append(day_hl[pd] if pd is not None else None)
    return result


def session_signal(ctx, pdh, pdl, levels):
    closes = ctx.closes
    highs = ctx.highs
    lows = ctx.lows
    volumes = ctx.volumes
    atr_pct = ctx.atr_pct
    price = closes[-1]
    opens = ctx.opens
    last_open = opens[-1] if opens and len(opens) >= 1 else (closes[-2] if len(closes) >= 2 else price)
    last_high, last_low, last_close = highs[-1], lows[-1], closes[-1]
    ema5 = pb._ema(volumes, 5)
    ema10 = pb._ema(volumes, 10)
    vol_osc = 100.0 * (ema5 - ema10) / max(ema10, 1e-9)
    bonus = pb.VOLUME_BONUS if vol_osc > 20.0 else 0.0
    body = abs(last_close - last_open)
    lower_wick = min(last_open, last_close) - last_low
    upper_wick = last_high - max(last_open, last_close)

    action = "HOLD"
    kind = None
    level = None
    confidence = 0.22
    if last_low < pdl:
        if last_close > pdl and lower_wick > body:
            action, confidence, kind, level = "BUY", round(0.64 + bonus, 4), "rejection", pdl
        elif last_close <= pdl:
            action, confidence, kind, level = "SELL", round(0.61 + bonus, 4), "break", pdl
    elif last_high > pdh:
        if last_close < pdh and upper_wick > body:
            action, confidence, kind, level = "SELL", round(0.64 + bonus, 4), "rejection", pdh
        elif last_close >= pdh:
            action, confidence, kind, level = "BUY", round(0.61 + bonus, 4), "break", pdh

    if action == "HOLD":
        levels["session_hold"] += 1
        return None, None, None, None

    levels[f"session_{action}_{kind}"] += 1
    if _false_break(closes, level, action):
        levels["session_false_break"] += 1
        return None, None, None, None

    if action == "BUY":
        if kind == "break":
            stop_level = min(lows[-SWING_BARS - 1:-1])
            rule = f"Close above prior-day high {level:.5f}; stop below the {SWING_BARS}-bar swing low."
        else:
            stop_level = min(level, min(lows[-SWING_BARS:]))
            rule = f"Wick rejection at prior-day low {level:.5f}; stop below the rejection low."
    else:
        if kind == "break":
            stop_level = max(highs[-SWING_BARS - 1:-1])
            rule = f"Close below prior-day low {level:.5f}; stop above the {SWING_BARS}-bar swing high."
        else:
            stop_level = max(level, max(highs[-SWING_BARS:]))
            rule = f"Wick rejection at prior-day high {level:.5f}; stop above the rejection high."

    signal = _build_structural_signal(
        "pivot-breakout",
        action,
        confidence,
        price,
        atr_pct,
        max(atr_pct * price, price * 1e-9),
        stop_level,
        rule,
        "Stop beyond the swing or prior-day level; target 2R; exit on a failed breakout.",
    )
    if signal.action == "HOLD":
        if "ATR cap" in signal.entry_rule:
            levels["session_risk_cap"] += 1
        elif "winning side" in signal.entry_rule:
            levels["session_wrong_side"] += 1
        else:
            levels["session_guard_other"] += 1
        return None, signal, None, None
    levels["session_entry"] += 1
    return signal, signal, kind, vol_osc > 20.0


def window_stats(rows):
    parts = []
    tot = 0.0
    for a, b, w in WINDOWS:
        sub = [r for r in rows if a <= r["i"] < b]
        n = len(sub)
        net = sum(r["net"] for r in sub) / n if n else 0.0
        parts.append((w, n, net))
        tot += sum(r["net"] for r in sub)
    n_all = len(rows)
    return parts, (tot / n_all if n_all else 0.0)


def fmt(tag, rows):
    parts, tot = window_stats(rows)
    text = " | ".join(f"{w} {n} / {net:+.4f}%" for w, n, net in parts)
    print(f"{tag}: {text} | total {len(rows)} / {tot:+.4f}%", flush=True)


def main() -> None:
    module = pb.create_module()
    sessions = session_levels_by_bar()
    levels = Counter()
    base = []
    added = []
    t0 = time.time()
    for i in range(60, len(BARS)):
        sl = BARS[max(0, i - WINDOW + 1): i + 1]
        ctx = make_context(sl)
        sig = module.evaluate(ctx)
        if i + H >= len(BARS):
            continue
        entry_price = BARS[i][4]
        future_price = BARS[i + H][4]
        if sig.action in ("BUY", "SELL"):
            ret = (future_price / entry_price - 1.0) if sig.action == "BUY" else (entry_price - future_price) / entry_price
            base.append({"i": i, "side": sig.action, "net": ret * 100.0 - COST, "entry_rule": sig.entry_rule})
            continue
        pd = sessions[i]
        if pd is None:
            continue
        sess, raw, kind, vol_confirmed = session_signal(ctx, pd[0], pd[1], levels)
        if sess is None:
            continue
        ret = (future_price / entry_price - 1.0) if sess.action == "BUY" else (entry_price - future_price) / entry_price
        added.append({
            "i": i,
            "side": sess.action,
            "net": ret * 100.0 - COST,
            "entry_rule": sess.entry_rule,
            "kind": kind,
            "vol_confirmed": vol_confirmed,
        })
        if len(added) <= 5:
            print("sample added:", i, sess.action, sess.entry_rule[:90], "net", round(ret * 100.0 - COST, 4))
    print(f"baseline+session pass done in {time.time()-t0:.1f}s")
    fmt("baseline", base)
    fmt("added (PDH/PDL fallback)", added)
    fmt("combined", base + added)
    for kind in ("break", "rejection"):
        fmt(f"added kind={kind}", [r for r in added if r["kind"] == kind])
    for flag in (True, False):
        fmt(f"added vol_confirmed={flag}", [r for r in added if r["vol_confirmed"] is flag])
    fmt("added break + vol_confirmed", [r for r in added if r["kind"] == "break" and r["vol_confirmed"]])
    print("session candidate counts:", dict(levels))
    print("sides: base", Counter(r["side"] for r in base), "added", Counter(r["side"] for r in added))
    if added:
        print("added net: W2/W1/W0 window details above")
        import statistics
        print("added mean net:", round(statistics.mean(r["net"] for r in added), 4),
              "median:", round(statistics.median(r["net"] for r in added), 4))


if __name__ == "__main__":
    main()
