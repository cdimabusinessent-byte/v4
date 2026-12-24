"""Signal-engine accuracy report: NO trades. Count signals generated and how
many were accurate (price moved >= 0.5 ATR in the signaled direction over the
next 5 bars). Reports per walk-forward window."""
import json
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

def and_signal(i, names):
    sigs = [FEATURES[n](i) for n in names]
    if any(s is None for s in sigs): return None
    if len(set(sigs)) == 1: return sigs[0]
    return None

# Candidate signal engines to evaluate
engines = {
    "macd+body": ["macd", "body"],
    "mom5+body": ["mom5", "body"],
    "macd alone": ["macd"],
    "body alone": ["body"],
    "mom5 alone": ["mom5"],
}

windows = [("ALL", set(valid_idx)), ("W1", w1), ("W2", w2), ("W3", w3)]

print("=" * 70)
print("SIGNAL ENGINE ACCURACY (no trades, 5-bar horizon, 0.5 ATR threshold)")
print("=" * 70)

for eng_name, names in engines.items():
    print(f"\n--- Signal engine: {eng_name} ---")
    # function to get signal
    def sigfn(i, n=names):
        if len(n) == 1:
            return FEATURES[n[0]](i)
        return and_signal(i, n)
    for wname, wset in windows:
        total = 0; long_n = 0; short_n = 0
        long_acc = 0; short_acc = 0
        for i in wset:
            if i not in labels: continue
            s = sigfn(i)
            if s is None: continue
            total += 1
            if s == "long":
                long_n += 1
                if labels[i] == "long": long_acc += 1
            else:
                short_n += 1
                if labels[i] == "short": short_acc += 1
        prec_long = long_acc/long_n if long_n else 0.0
        prec_short = short_acc/short_n if short_n else 0.0
        prec_all = (long_acc+short_acc)/total if total else 0.0
        print(f"  {wname}: signals={total:4d} (L={long_n:3d} S={short_n:3d})  "
              f"accurate={long_acc+short_acc:4d}  precision={prec_all:5.1%}  "
              f"(long {prec_long:5.1%}, short {prec_short:5.1%})")

# Also report label distribution per window for context
print("\n--- Label distribution (ground truth) ---")
for wname, wset in windows:
    nl = sum(1 for i in wset if i in labels and labels[i]=="long")
    ns = sum(1 for i in wset if i in labels and labels[i]=="short")
    nf = sum(1 for i in wset if i in labels and labels[i]=="flat")
    tot = nl+ns+nf
    print(f"  {wname}: total={tot:4d} long={nl:4d} ({nl/tot:5.1%}) short={ns:4d} ({ns/tot:5.1%}) flat={nf:4d} ({nf/tot:5.1%})")
