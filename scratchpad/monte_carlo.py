"""Monte Carlo bootstrap on saved 6-month trade nets."""
import json, random
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parents[1]
fname = sys.argv[1] if len(sys.argv) > 1 else "backtest_6m_results.json"
res = json.loads((ROOT / "scratchpad" / fname).read_text())
random.seed(42)

for name in ("trend-following", "mean-reversion"):
    nets = res["stats"][name]["trade_nets"]
    n = len(nets)
    if n == 0:
        continue
    base_exp = sum(nets) / n
    base_wr = sum(1 for x in nets if x > 0) / n
    sims = 5000
    exps = []
    wrs = []
    for _ in range(sims):
        sample = [random.choice(nets) for _ in range(n)]
        exps.append(sum(sample) / n)
        wrs.append(sum(1 for x in sample if x > 0) / n)
    exps.sort(); wrs.sort()
    p5 = exps[int(0.05 * sims)]; p50 = exps[int(0.50 * sims)]; p95 = exps[int(0.95 * sims)]
    wr5 = wrs[int(0.05 * sims)]; wr50 = wrs[int(0.50 * sims)]
    prob_pos = sum(1 for e in exps if e > 0) / sims
    print(f"{name}: n={n} base_exp={base_exp:.3%} base_wr={base_wr:.1%}")
    print(f"  exp p5={p5:.3%} p50={p50:.3%} p95={p95:.3%}  P(exp>0)={prob_pos:.1%}")
    print(f"  wr p5={wr5:.1%} p50={wr50:.1%}")
