import json, sys, csv
print('start', flush=True)
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
print('path inserted', flush=True)
from app.config import Settings
print('settings imported', flush=True)
from app.domain.strategy.engine import PaperStrategyEngine
print('engine imported', flush=True)
from app.domain.strategy.regime import RegimeClassifier
print('regime imported', flush=True)

print('loading bars', flush=True)
bars = json.loads(Path("bars.json").read_text())
print('bars loaded', len(bars), flush=True)
def series_upto(i):
    sl = bars[:i+1]
    return {"opens":[b[1] for b in sl],"highs":[b[2] for b in sl],"lows":[b[3] for b in sl],"closes":[b[4] for b in sl],"volumes":[b[5] for b in sl]}

print('creating settings', flush=True)
settings = Settings(enabled_strategies="trend-following")
print('creating engine', flush=True)
engine = PaperStrategyEngine(settings)
print('creating rc', flush=True)
rc = RegimeClassifier()
print('ready', flush=True)
H=24
windows=[(0,7000,"W0"),(7000,14000,"W1"),(14000,21000,"W2")]

rows=[]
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
    # vol band via regime classifier on slice up to entry_bar+1
    sl2=bars[:entry_bar+2]
    ss={"opens":[b[1] for b in sl2],"highs":[b[2] for b in sl2],"lows":[b[3] for b in sl2],"closes":[b[4] for b in sl2],"volumes":[b[5] for b in sl2]}
    rs=rc.classify(ss)
    vol=rs.volatility
    entry_price=bars[entry_bar][4]
    future_price=bars[entry_bar+H][4]
    ret=(future_price/entry_price-1)*100
    rows.append((wname, entry_bar, drift, vol, ret))

# write csv
with open("features.csv","w",newline="") as f:
    w=csv.writer(f)
    w.writerow(["window","entry_bar","drift500","vol","ret"])
    for r in rows:
        w.writerow(r)
print("total signals", len(rows))
# summary by vol and drift bins
from collections import defaultdict
for wname in ["W0","W1","W2"]:
    sub=[r for r in rows if r[0]==wname]
    print(wname, "n=",len(sub), "avgret=", round(sum(r[4] for r in sub)/len(sub),4) if sub else 0)
# drift abs bins
for lo,hi in [(0,0.005),(0.005,0.01),(0.01,0.02),(0.02,1)]:
    sub=[r for r in rows if lo<=abs(r[2])<hi]
    if sub:
        print(f"drift {lo}-{hi}: n={len(sub)} avg={sum(r[4] for r in sub)/len(sub):+.4f}% vol bands={set(r[3] for r in sub)}")
# vol bands
for v in ["low","normal","high"]:
    sub=[r for r in rows if r[3]==v]
    if sub:
        print(f"vol {v}: n={len(sub)} avg={sum(r[4] for r in sub)/len(sub):+.4f}%")