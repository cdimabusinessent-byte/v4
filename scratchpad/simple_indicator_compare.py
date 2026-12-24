"""Walk-forward: simple price indicators vs 44-feature engine, 0.5 ATR / 5-bar target."""
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
HORIZON = 5; ATR_THRESHOLD = 0.5; WARMUP = 60; N_WINDOWS = 4

payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = [float(b[0]) for b in bars]; opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]; volumes=[float(b[5]) for b in bars]
n=len(closes)

def atr_series(h,l,c,period=14):
    tr=np.zeros(n); tr[0]=h[0]-l[0]
    for i in range(1,n): tr[i]=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
    a=np.zeros(n); a[period-1]=tr[:period].mean()
    for i in range(period,n): a[i]=(a[i-1]*(period-1)+tr[i])/period
    return a
atr=atr_series(highs,lows,closes)

def ema(vals, p):
    out=[0.0]*n; out[0]=vals[0]; alpha=2/(p+1)
    for i in range(1,n): out[i]=vals[i]*alpha+out[i-1]*(1-alpha)
    return out
ema5=ema(closes,5); ema20=ema(closes,20)

def rsi_series(c, period=14):
    out=[50.0]*n
    g=[0.0]*n; ls=[0.0]*n
    for i in range(1,n):
        d=c[i]-c[i-1]; g[i]=d if d>0 else 0.0; ls[i]=-d if d<0 else 0.0
    ag=sum(g[1:period+1])/period; al=sum(ls[1:period+1])/period
    out[period]=100.0 if al==0 else 100-100/(1+ag/al)
    for i in range(period+1,n):
        ag=(ag*(period-1)+g[i])/period; al=(al*(period-1)+ls[i])/period
        out[i]=100.0 if al==0 else 100-100/(1+ag/al)
    return out
rsi=rsi_series(closes,14)

labels={}
for i in range(MIN_BARS-1, n):
    if i+HORIZON < n and atr[i]>0:
        fwd=(closes[i+HORIZON]-closes[i])/atr[i]
        labels[i]="long" if fwd>=ATR_THRESHOLD else ("short" if fwd<=-ATR_THRESHOLD else "flat")

edges=[WARMUP + k*(n-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]

def run_rule(rule_name, direction_fn):
    tot={"scored":0,"hit":0,"long":0,"short":0,"flat":0}
    for w in range(N_WINDOWS):
        lo,hi=edges[w],edges[w+1]
        test=[i for i in range(MIN_BARS-1,n) if lo<=i<hi and i in labels]
        ln=sn=fn=hits=scored=0
        for i in test:
            d=direction_fn(i)
            if d=="flat":
                fn+=1; 
                # flat counts as no signal; skip accuracy
                continue
            fwd=(closes[i+HORIZON]-closes[i])/atr[i]
            ok = (fwd>=ATR_THRESHOLD) if d=="long" else (fwd<=-ATR_THRESHOLD)
            scored+=1; hits+=int(ok)
            if d == "long":
                ln += 1
            else:
                sn += 1
        acc=100.0*hits/scored if scored else 0.0
        print(f"{rule_name} Win{w+1}: long={ln} short={sn} flat={fn} scored={scored} accurate={hits} acc={acc:.1f}%")
        tot["long"]+=ln; tot["short"]+=sn; tot["flat"]+=fn; tot["scored"]+=scored; tot["hit"]+=hits
    acc=100.0*tot["hit"]/tot["scored"] if tot["scored"] else 0.0
    print(f"{rule_name} TOTAL: long={tot['long']} short={tot['short']} flat={tot['flat']} scored={tot['scored']} accurate={tot['hit']} acc={acc:.1f}%\n")
    return tot

# EMA crossover: long if EMA5>EMA20 else short (no flat)
run_rule("EMA5/20 crossover", lambda i: "long" if ema5[i]>ema20[i] else "short")

# RSI threshold: long if RSI>55, short if RSI<45, else flat
run_rule("RSI>55/<45", lambda i: "long" if rsi[i]>55 else ("short" if rsi[i]<45 else "flat"))

# RSI 50 split: long if RSI>50 else short (no flat)
run_rule("RSI>50/<50", lambda i: "long" if rsi[i]>50 else "short")

# EMA crossover event only: signal only when direction changes vs previous bar
prev_dir={}
for i in range(MIN_BARS, n):
    prev_dir[i] = "long" if ema5[i-1]>ema20[i-1] else "short"
def cross_event(i):
    if i<MIN_BARS: return "flat"
    cur="long" if ema5[i]>ema20[i] else "short"
    if i-1 in prev_dir and prev_dir[i]!=cur:
        return cur
    return "flat"
run_rule("EMA cross EVENT", cross_event)

