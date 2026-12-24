"""Tune simple indicators with filters; walk-forward signal counts & accuracy."""
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
HORIZON=5; ATR_THRESHOLD=0.5; WARMUP=60; N_WINDOWS=4

payload=json.loads(DATA.read_text()); bars=payload["bars"]
times=[float(b[0]) for b in bars]; opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]; volumes=[float(b[5]) for b in bars]
n=len(closes)

def atr_series(h,l,c,period=14):
    tr=np.zeros(n); tr[0]=h[0]-l[0]
    for i in range(1,n): tr[i]=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
    a=np.zeros(n); a[period-1]=tr[:period].mean()
    for i in range(period,n): a[i]=(a[i-1]*(period-1)+tr[i])/period
    return a
atr=atr_series(highs,lows,closes)

def ema(vals,p):
    out=[0.0]*n; out[0]=vals[0]; alpha=2/(p+1)
    for i in range(1,n): out[i]=vals[i]*alpha+out[i-1]*(1-alpha)
    return out
ema5=ema(closes,5); ema20=ema(closes,20); ema50=ema(closes,50); ema200=ema(closes,200)

def rsi_series(c,period=14):
    out=[50.0]*n; g=[0.0]*n; ls=[0.0]*n
    for i in range(1,n):
        d=c[i]-c[i-1]; g[i]=d if d>0 else 0.0; ls[i]=-d if d<0 else 0.0
    ag=sum(g[1:period+1])/period; al=sum(ls[1:period+1])/period
    out[period]=100.0 if al==0 else 100-100/(1+ag/al)
    for i in range(period+1,n):
        ag=(ag*(period-1)+g[i])/period; al=(al*(period-1)+ls[i])/period
        out[i]=100.0 if al==0 else 100-100/(1+ag/al)
    return out
rsi=rsi_series(closes,14)

hour_arr=[int(times[i]%86400)//3600 for i in range(n)]
atr_pct=[0.5]*n
for i in range(100,n):
    w=atr[i-99:i+1]; atr_pct[i]=sum(1 for x in w if x<=atr[i])/len(w)

labels={}
for i in range(MIN_BARS-1,n):
    if i+HORIZON<n and atr[i]>0:
        fwd=(closes[i+HORIZON]-closes[i])/atr[i]
        labels[i]="long" if fwd>=ATR_THRESHOLD else ("short" if fwd<=-ATR_THRESHOLD else "flat")

edges=[WARMUP + k*(n-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]

def eval_rule(name, fn):
    tot={"scored":0,"hit":0,"long":0,"short":0,"flat":0}
    for w in range(N_WINDOWS):
        lo,hi=edges[w],edges[w+1]
        test=[i for i in range(MIN_BARS-1,n) if lo<=i<hi and i in labels]
        for i in test:
            d=fn(i)
            if d=="flat":
                tot["flat"]+=1; continue
            fwd=(closes[i+HORIZON]-closes[i])/atr[i]
            ok=(fwd>=ATR_THRESHOLD) if d=="long" else (fwd<=-ATR_THRESHOLD)
            tot["scored"]+=1; tot["hit"]+=int(ok)
            if d=="long": tot["long"]+=1
            else: tot["short"]+=1
    acc=100.0*tot["hit"]/tot["scored"] if tot["scored"] else 0.0
    print(f"{name:46s} signals={tot['scored']:6d} long={tot['long']:5d} short={tot['short']:5d} flat={tot['flat']:6d} acc={acc:5.2f}%")

def base(i):
    return "long" if ema5[i]>ema20[i] else "short"

def ema200trend(i):
    if ema5[i]>ema20[i] and closes[i]>ema200[i]: return "long"
    if ema5[i]<ema20[i] and closes[i]<ema200[i]: return "short"
    return "flat"

def ema50trend(i):
    if ema5[i]>ema20[i] and ema20[i]>ema50[i]: return "long"
    if ema5[i]<ema20[i] and ema20[i]<ema50[i]: return "short"
    return "flat"

def strong(i):
    if abs(ema5[i]-ema20[i])/atr[i]>0.3:
        return "long" if ema5[i]>ema20[i] else "short"
    return "flat"

def highvol(i):
    if atr_pct[i]>0.5:
        return "long" if ema5[i]>ema20[i] else "short"
    return "flat"

def session(i):
    if 7<=hour_arr[i]<=16:
        return "long" if ema5[i]>ema20[i] else "short"
    return "flat"

def rsiagree(i):
    if ema5[i]>ema20[i] and rsi[i]>50: return "long"
    if ema5[i]<ema20[i] and rsi[i]<50: return "short"
    return "flat"

def combo(i):
    if not (7<=hour_arr[i]<=16 and atr_pct[i]>0.5): return "flat"
    if ema5[i]>ema20[i] and closes[i]>ema200[i]: return "long"
    if ema5[i]<ema20[i] and closes[i]<ema200[i]: return "short"
    return "flat"

def ema2050strong(i):
    if abs(ema20[i]-ema50[i])/atr[i]>0.5:
        return "long" if ema20[i]>ema50[i] else "short"
    return "flat"

def rsisess(i):
    if 7<=hour_arr[i]<=16:
        return "long" if rsi[i]>50 else "short"
    return "flat"
def emarsisess(i):
    if 7<=hour_arr[i]<=16:
        if ema5[i]>ema20[i] and rsi[i]>50: return "long"
        if ema5[i]<ema20[i] and rsi[i]<50: return "short"
    return "flat"
eval_rule("RSI session 7-16", rsisess)
eval_rule("EMA+RSI session 7-16", emarsisess)
eval_rule("EMA5/20 (base)", base)
eval_rule("EMA + price vs EMA200", ema200trend)
eval_rule("EMA + EMA20 vs EMA50", ema50trend)
eval_rule("EMA strong (diff>0.3 ATR)", strong)
eval_rule("EMA + high vol (atr_pct>0.5)", highvol)
eval_rule("EMA + session 7-16UTC", session)
eval_rule("EMA + RSI agree", rsiagree)
eval_rule("EMA+EMA200+session+vol", combo)
eval_rule("EMA20/50 strong", ema2050strong)
