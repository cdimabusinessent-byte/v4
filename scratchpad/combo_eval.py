"""Evaluate 2- and 3-feature combinations for trend direction precision.

Precomputes feature signals once, then tests combos (AND agreement, and majority
vote for 3 features) for precision and support per walk-forward window.
"""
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

# precompute signal matrix: idx -> {feat: "long"/"short"/None}
feat_names = list(FEATURES.keys())
idx_list = valid_idx
sig_matrix = {i: {f: FEATURES[f](i) for f in feat_names} for i in idx_list}

windows = [("ALL", set(valid_idx)), ("W1", w1), ("W2", w2), ("W3", w3)]

def combo_signal(i, names, mode):
    sigs = [sig_matrix[i][f] for f in names]
    if mode == "AND":
        if any(s is None for s in sigs): return None
        if len(set(sigs)) == 1: return sigs[0]
        return None
    # majority
    cnt_l = sum(1 for s in sigs if s == "long")
    cnt_s = sum(1 for s in sigs if s == "short")
    if cnt_l >= 2 and cnt_l > cnt_s: return "long"
    if cnt_s >= 2 and cnt_s > cnt_l: return "short"
    return None

def eval_combo(names, mode, idx_set):
    n_l = n_s = tp_l = tp_s = 0
    for i in idx_set:
        if i not in labels: continue
        sig = combo_signal(i, names, mode)
        if sig == "long":
            n_l += 1
            if labels[i] == "long": tp_l += 1
        elif sig == "short":
            n_s += 1
            if labels[i] == "short": tp_s += 1
    return n_l, (tp_l/n_l if n_l else 0.0), n_s, (tp_s/n_s if n_s else 0.0)

t0 = time.time()
results = []
for r in (2, 3):
    for combo in itertools.combinations(feat_names, r):
        for mode in (["AND"] if r == 2 else ["AND", "majority"]):
            wres = {}
            for wname, wset in windows:
                wres[wname] = eval_combo(combo, mode, wset)
            has_support = any((wres[w][0] >= 20 or wres[w][2] >= 20) for w in ("W1","W2","W3"))
            if not has_support:
                continue
            def avg_prec(dir_i, prec_i):
                ps = [wres[w][prec_i] for w in ("W1","W2","W3") if wres[w][dir_i] >= 15]
                return (sum(ps)/len(ps)) if ps else 0.0
            avg_l = avg_prec(0, 1); avg_s = avg_prec(2, 3)
            best_avg = max(avg_l, avg_s)
            best_dir = "long" if avg_l >= avg_s else "short"
            results.append((best_avg, combo, mode, best_dir, avg_l, avg_s, wres))

results.sort(key=lambda x: x[0], reverse=True)
print(f"done in {time.time()-t0:.1f}s, {len(results)} combos with support")

print(f"\n{'avgPrec':>8s} {'dir':>6s} {'mode':>9s} combo")
for best_avg, combo, mode, best_dir, avg_l, avg_s, wres in results[:30]:
    print(f"{best_avg:8.1%} {best_dir:>6s} {mode:>9s} {'+'.join(combo)}")
    for w in ("W1","W2","W3"):
        n_l, pl, n_s, ps = wres[w]
        print(f"           {w}: L n={n_l:3d} {pl:5.1%}  S n={n_s:3d} {ps:5.1%}")

# consistent combos: min precision across 3 windows (support>=15 each)
print("\n--- Most consistent (min window precision, support>=15 all 3 windows) ---")
consistent = []
for best_avg, combo, mode, best_dir, avg_l, avg_s, wres in results:
    if best_dir == "long":
        ps = [wres[w][1] for w in ("W1","W2","W3") if wres[w][0] >= 15]
    else:
        ps = [wres[w][3] for w in ("W1","W2","W3") if wres[w][2] >= 15]
    if len(ps) < 3: continue
    consistent.append((min(ps), best_avg, combo, mode, best_dir, wres))
consistent.sort(reverse=True)
for mn, best_avg, combo, mode, best_dir, wres in consistent[:15]:
    print(f"min={mn:5.1%} avg={best_avg:5.1%} {best_dir:>6s} {mode:>9s} {'+'.join(combo)}")
    for w in ("W1","W2","W3"):
        n_l, pl, n_s, ps = wres[w]
        print(f"           {w}: L n={n_l:3d} {pl:5.1%}  S n={n_s:3d} {ps:5.1%}")
