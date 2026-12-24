import sys, time, itertools, json
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tune_worker as W

NAME="trend-following"
grid={
  "min_adx":[18,20,22,25],
  "BUY_ADX_MIN":[20,22,25],
  "BUY_ADX_MAX":[30,32,35],
  "BUY_DEPTH_MIN":[0.6,0.75],
}
END=1500
tasks=[]
for combo in itertools.product(*grid.values()):
    patches={"app.domain.strategy.modules.trend_following":{"BUY_ADX_MIN":combo[1],"BUY_ADX_MAX":combo[2],"BUY_DEPTH_MIN":combo[3]}}
    params={"min_adx":combo[0]}
    tasks.append((patches,params))
print("num tasks", len(tasks))

results=[]
t0=time.time()
with ProcessPoolExecutor(max_workers=2) as ex:
    futs={ex.submit(W.evaluate_combo, NAME, p, mp, END): (p,mp) for p,mp in tasks}
    for f in as_completed(futs):
        r=f.result()
        results.append(r)
        print(f"n={r['n']} wr={r['wr']:.2f} exp={r['exp']:.4f} params={r['params']} patches={r['patches']}", flush=True)
results.sort(key=lambda x:(x['wr'],x['n']), reverse=True)
out=Path(__file__).resolve().parents[1]/"scratchpad"/"tune_tf2.json"
json.dump(results[:20], open(out,"w"), indent=2)
print("done in", round(time.time()-t0,1), "saved", out)
