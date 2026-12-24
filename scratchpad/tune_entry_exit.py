"""Tune entry (immediate / pullback / next-bar) and exit (trailing + time stop)
on top of combo trend signals. Cost = 2 bp."""
import json, math, os, time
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
highs = ns["highs"]; lows = ns["lows"]; closes = ns["closes"]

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

COST = 0.0002

def simulate(names, entry_mode, trail_dist, max_hold, pullback_atr=0.3, max_wait=3, tp_cap=None, idx_set=None):
    if idx_set is None: idx_set = set(valid_idx)
    trades = []
    i = min(idx_set)
    n = len(closes)
    while i < n:
        if i not in idx_set:
            i += 1; continue
        sig = combo_signal(i, names)
        if sig not in ("long", "short"):
            i += 1; continue
        d = 1 if sig == "long" else -1
        a0 = atr_at(i)
        if a0 is None or a0 <= 0:
            i += 1; continue
        # determine entry bar
        entry_bar = None
        if entry_mode == "immediate":
            entry_bar = i
        elif entry_mode == "next_bar":
            if i + 1 < n: entry_bar = i + 1
        elif entry_mode == "pullback":
            # wait up to max_wait bars for a retracement of pullback_atr
            target = closes[i] - d*pullback_atr*a0
            for k in range(1, max_wait+1):
                j = i + k
                if j >= n: break
                if (d == 1 and lows[j] <= target) or (d == -1 and highs[j] >= target):
                    entry_bar = j
                    break
        if entry_bar is None or entry_bar >= n:
            i += 1; continue
        entry = closes[entry_bar]
        a = atr_at(entry_bar)
        if a is None or a <= 0:
            i += 1; continue
        # trailing stop state
        best = entry
        sl = entry - d*trail_dist*a  # initial sl = trail_dist behind entry
        # if a fixed tp cap
        tp = (entry + d*tp_cap*a) if tp_cap else None
        exit_price = None; exit_reason = None; held = 0
        j = entry_bar + 1
        while j < n and held < max_hold:
            held += 1
            if d == 1:
                if highs[j] > best: best = highs[j]
            else:
                if lows[j] < best: best = lows[j]
            # update trailing sl
            if d == 1:
                tsl = best - trail_dist*a
                if tsl > sl: sl = tsl
            else:
                tsl = best + trail_dist*a
                if tsl < sl: sl = tsl
            # check exits
            sl_hit = (lows[j] <= sl) if d == 1 else (highs[j] >= sl)
            tp_hit = (tp is not None) and ((highs[j] >= tp) if d == 1 else (lows[j] <= tp))
            if sl_hit and tp_hit:
                exit_price = sl; exit_reason = "SL"; break
            if sl_hit:
                exit_price = sl; exit_reason = "SL"; break
            if tp_hit:
                exit_price = tp; exit_reason = "TP"; break
            j += 1
        if exit_price is None:
            exit_price = closes[min(j-1, n-1)]
            exit_reason = "TIME"
        raw = d*(exit_price - entry)/entry
        net = raw - COST
        trades.append({"net": net, "win": net > 0, "reason": exit_reason})
        i = (j if exit_price is not None else entry_bar) + 1
        if i <= entry_bar: i = entry_bar + 1
    return trades

COMBOS = {"macd+body": ["macd","body"], "mom5+body": ["mom5","body"]}
windows = [("W1", w1), ("W2", w2), ("W3", w3)]

entry_modes = ["immediate", "next_bar", "pullback"]
trail_dists = [0.5, 1.0, 1.5]
holds = [12, 24]
tp_caps = [None, 2.0]

best_overall = []
for combo_name, names in COMBOS.items():
    print(f"\n========== {combo_name} ==========")
    for em in entry_modes:
        for td in trail_dists:
            for mh in holds:
                for tpc in tp_caps:
                    # evaluate across windows
                    wresults = []
                    for wname, wset in windows:
                        tr = simulate(names, em, td, mh, tp_cap=tpc, idx_set=wset)
                        n = len(tr)
                        if n == 0:
                            wresults.append((wname, 0, 0.0, 0.0)); continue
                        wins = sum(1 for t in tr if t["win"])
                        wr = wins/n; exp = sum(t["net"] for t in tr)/n
                        wresults.append((wname, n, wr, exp))
                    # aggregate
                    alltr = simulate(names, em, td, mh, tp_cap=tpc, idx_set=set(valid_idx))
                    an = len(alltr)
                    awr = sum(1 for t in alltr if t["win"])/an if an else 0
                    aexp = sum(t["net"] for t in alltr)/an if an else 0
                    # print only promising: any window positive exp
                    if any(wr[3] > 0 for wr in wresults):
                        print(f"\n  entry={em} trail={td} hold={mh} tp_cap={tpc}")
                        for wname, n, wr, exp in wresults:
                            print(f"    {wname}: n={n:3d} WR={wr:5.1%} exp={exp:+.4%}")
                        print(f"    ALL : n={an:3d} WR={awr:5.1%} exp={aexp:+.4%}")
                    best_overall.append((aexp, combo_name, em, td, mh, tpc, an, awr, [w[3] for w in wresults]))

# top 10 by aggregate exp
best_overall.sort(key=lambda x: x[0], reverse=True)
print("\n\n=== TOP 10 by aggregate expectancy ===")
for aexp, cn, em, td, mh, tpc, an, awr, wexps in best_overall[:10]:
    print(f"exp={aexp:+.4%} n={an:3d} WR={awr:5.1%} {cn} entry={em} trail={td} hold={mh} tp={tpc} wexps={[round(x,4) for x in wexps]}")
