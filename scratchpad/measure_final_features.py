import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine
from app.domain.strategy.regime import RegimeClassifier

bars = json.loads(Path("bars.json").read_text())
def series_upto(i):
    sl = bars[:i+1]
    return {"opens":[b[1] for b in sl],"highs":[b[2] for b in sl],"lows":[b[3] for b in sl],"closes":[b[4] for b in sl],"volumes":[b[5] for b in sl]}

settings = Settings(enabled_strategies="trend-following")
engine = PaperStrategyEngine(settings)
rc = RegimeClassifier()

H=24
windows=[(0,7000,"W0"),(7000,14000,"W1"),(14000,21000,"W2")]
out=[]
for i in range(60, len(bars)):
    if i % 1000 == 0:
        print('progress', i, flush=True)
    s=series_upto(i)
    try:
        dec=engine.evaluate(s,"1h")
    except Exception as e:
        continue
    if dec.action!="BUY":
        continue
    entry_bar=i-1
    if entry_bar+H>=len(bars):
        continue
    wname=None
    for a,b,name in windows:
        if a<=entry_bar<b: wname=name;break
    if wname is None: continue
    lookback=min(500,len(bars[:entry_bar+1])-1)
    base=bars[entry_bar-lookback][4] if lookback>0 else bars[0][4]
    drift=(bars[entry_bar][4]/base)-1.0 if base else 0.0
    sl2=bars[:entry_bar+2]
    ss={"opens":[b[1] for b in sl2],"highs":[b[2] for b in sl2],"lows":[b[3] for b in sl2],"closes":[b[4] for b in sl2],"volumes":[b[5] for b in sl2]}
    rs=rc.classify(ss)
    entry_price=bars[entry_bar][4]
    future_price=bars[entry_bar+H][4]
    ret=(future_price/entry_price-1)*100
    out.append((wname, entry_bar, drift, rs.volatility, ret, dec.ev_bps))

import csv
with open("final_features.csv","w",newline="") as f:
    w=csv.writer(f); w.writerow(["window","entry_bar","drift500","vol","ret","ev_bps"])
    for r in out: w.writerow(r)
print("total final BUYs", len(out))
for wname in ["W0","W1","W2"]:
    sub=[r for r in out if r[0]==wname]
    if sub:
        print(wname, "n=",len(sub), "avgret=", round(sum(r[4] for r in sub)/len(sub),4))