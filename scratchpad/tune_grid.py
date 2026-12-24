import json, sys, time, itertools
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tune_one as T

NAME="trend-following"
grid={
  "min_adx":[20,25,30,35],
  "buy_adx_min":[20,25],
  "buy_adx_max":[30,35,40,50],
  "buy_depth_min":[0.5,0.75,1.0],
}
END=1200
best=[]
for combo in itertools.product(*grid.values()):
    params=dict(zip(grid.keys(),combo))
    import app.domain.strategy.modules.trend_following as tf
    tf.BUY_ADX_MIN=params["buy_adx_min"]
    tf.BUY_ADX_MAX=params["buy_adx_max"]
    tf.BUY_DEPTH_MIN=params["buy_depth_min"]
    mp={"min_adx":params["min_adx"]}
    t=time.time()
    n,wr,exp=T.run_one(NAME, params=mp, end=END)
    best.append((wr,n,exp,params))
    print(f"{params} -> n={n} wr={wr:.2f} exp={exp:.4f} t={time.time()-t:.0f}", flush=True)

best.sort(key=lambda x:(x[0],x[1]), reverse=True)
print("\nTOP 10:")
for b in best[:10]:
    print(b)
out=Path(__file__).resolve().parents[1]/"scratchpad"/"tune_tf.json"
json.dump([{"wr":b[0],"n":b[1],"exp":b[2],"params":b[3]} for b in best[:20]], open(out,"w"), indent=2)
print("saved", out)
