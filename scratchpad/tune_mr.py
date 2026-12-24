import sys, time, itertools, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scratchpad"))
import tune_one as T

NAME="mean-reversion"
grid={"z_threshold":[1.8,2.0,2.2,2.5],"max_adx":[15.0,18.0,20.0,22.0]}
END=1500
best=[]
for z,ma in itertools.product(grid["z_threshold"],grid["max_adx"]):
    params={"z_threshold":z,"max_adx":ma}
    t=time.time()
    n,wr,exp=T.run_one(NAME,params=params,end=END)
    best.append((wr,n,exp,params))
    print(f"z={z} max_adx={ma} -> n={n} wr={wr:.2f} exp={exp:.4f} t={time.time()-t:.0f}", flush=True)
best.sort(key=lambda x:(x[0],x[1]), reverse=True)
print("\nTOP:")
for b in best[:8]: print(b)
out=Path(__file__).resolve().parents[1]/"scratchpad"/"tune_mr.json"
json.dump(best, open(out,"w"), indent=2)
print("saved", out)
