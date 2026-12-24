"""Test exit management (TP, SL, trailing, time stop) on combo trend signals."""
import json, math, itertools, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "scratchpad" / "signal_eval.py").read_text()
cut = src.split("# base rates")[0]
ns = {"__file__": str(ROOT / "scratchpad" / "signal_eval.py")}
exec(cut, ns)

FEATURES = ns["FEATURES"]
labels = ns["labels"]
valid_idx = ns["valid_idx"]
w1 = ns["w1"]; w2 = ns["w2"]; w3 = ns["w3"]
highs = ns["highs"]; lows = ns["lows"]; closes = ns["closes"]; opens = ns["opens"]

# precompute signals
def combo_signal(i, names):
    sigs = [FEATURES[n](i) for n in names]
    if any(s is None for s in sigs): return None
    if len(set(sigs)) == 1: return sigs[0]
    return None

def atr_at(i, period=14):
    trs = []
    for j in range(max(1, i-period+1), i+1):
        tr = max(highs[j]-lows[j], abs(highs[j]-closes[j-1]), abs(lows[j]-closes[j-1]))
        trs.append(tr)
    return sum(trs)/len(trs) if trs else None

COMBOS = {
    "macd+body": ["macd", "body"],
    "mom5+body": ["mom5", "body"],
}

def run_combo(combo_name, names, params, idx_set):
    tp_mult = params["tp"]; sl_mult = params["sl"]; trail = params["trail"]
    max_hold = params["hold"]; trail_dist = params["trail_dist"]
    import os
    COST = float(os.environ.get("COST_BPS", "8")) / 10000.0
    trades = []
    # iterate bars; enter when signal fires and no open position
    i = min(idx_set)
    n = len(closes)
    while i < n:
        if i not in idx_set or i not in labels:
            i += 1; continue
        sig = combo_signal(i, names)
        if sig not in ("long", "short"):
            i += 1; continue
        # check i in valid range for lookahead
        if i + 1 >= n:
            break
        d = 1 if sig == "long" else -1
        a = atr_at(i)
        if a is None or a <= 0:
            i += 1; continue
        entry = closes[i]
        sl = entry - d*sl_mult*a
        tp = entry + d*tp_mult*a
        best = entry
        exit_price = None
        exit_reason = None
        held = 0
        j = i + 1
        while j < n and held < max_hold:
            held += 1
            # update best
            if d == 1:
                if highs[j] > best: best = highs[j]
            else:
                if lows[j] < best: best = lows[j]
            # trailing sl
            eff_sl = sl
            if trail:
                if d == 1:
                    tsl = best - trail_dist*a
                    if tsl > eff_sl: eff_sl = tsl
                else:
                    tsl = best + trail_dist*a
                    if tsl < eff_sl: eff_sl = tsl
            # check SL hit (use low/high of bar)
            sl_hit = (lows[j] <= eff_sl) if d == 1 else (highs[j] >= eff_sl)
            tp_hit = (highs[j] >= tp) if d == 1 else (lows[j] <= tp)
            if sl_hit and tp_hit:
                # ambiguous; assume SL hit first (conservative)
                exit_price = eff_sl; exit_reason = "SL"; break
            if sl_hit:
                exit_price = eff_sl; exit_reason = "SL"; break
            if tp_hit:
                exit_price = tp; exit_reason = "TP"; break
            j += 1
        if exit_price is None:
            # time stop
            if j < n:
                exit_price = closes[j-1] if j-1 < n else closes[-1]
            else:
                exit_price = closes[-1]
            exit_reason = "TIME"
        # pnl
        raw = d*(exit_price - entry)/entry
        net = raw - COST
        trades.append({"entry_i": i, "exit_i": j, "reason": exit_reason, "net": net,
                       "win": net > 0})
        # advance past this trade
        i = j + 1
    return trades

PARAMS_LIST = [
    {"name": "TP1.0_SL1.0_notrail_T24", "tp": 1.0, "sl": 1.0, "trail": False, "trail_dist": 0.5, "hold": 24},
    {"name": "TP1.5_SL1.0_notrail_T24", "tp": 1.5, "sl": 1.0, "trail": False, "trail_dist": 0.5, "hold": 24},
    {"name": "TP2.0_SL1.0_notrail_T24", "tp": 2.0, "sl": 1.0, "trail": False, "trail_dist": 0.5, "hold": 24},
    {"name": "TP1.5_SL1.5_notrail_T24", "tp": 1.5, "sl": 1.5, "trail": False, "trail_dist": 0.5, "hold": 24},
    {"name": "TP2.0_SL1.5_notrail_T24", "tp": 2.0, "sl": 1.5, "trail": False, "trail_dist": 0.5, "hold": 24},
    {"name": "TP1.0_SL1.0_trail0.5_T24", "tp": 1.0, "sl": 1.0, "trail": True, "trail_dist": 0.5, "hold": 24},
]

windows = [("W1", w1), ("W2", w2), ("W3", w3)]

for combo_name, names in COMBOS.items():
    print(f"\n========== {combo_name} ==========")
    for p in PARAMS_LIST:
        print(f"\n--- {p['name']} ---")
        for wname, wset in windows:
            trades = run_combo(combo_name, names, p, wset)
            n = len(trades)
            if n == 0:
                print(f"  {wname}: 0 trades")
                continue
            wins = sum(1 for t in trades if t["win"])
            wr = wins/n
            exp = sum(t["net"] for t in trades)/n
            avg_win = sum(t["net"] for t in trades if t["win"])/max(1,wins)
            avg_loss = sum(t["net"] for t in trades if not t["win"])/max(1,n-wins)
            reasons = {}
            for t in trades: reasons[t["reason"]] = reasons.get(t["reason"],0)+1
            print(f"  {wname}: n={n:3d} WR={wr:5.1%} exp={exp:+.4%} avgW={avg_win:+.4%} avgL={avg_loss:+.4%} {reasons}")
        # full
        allset = set(valid_idx)
        trades = run_combo(combo_name, names, p, allset)
        n = len(trades)
        if n:
            wins = sum(1 for t in trades if t["win"])
            print(f"  ALL : n={n:3d} WR={wins/n:5.1%} exp={sum(t['net'] for t in trades)/n:+.4%}")
