"""Sweep label horizon H and ATR threshold T for v2 and v3 models.

Builds the v3 feature matrix once (v2 = first 31 columns), then for each (H,T)
computes labels and runs walk-forward. Reports micro-average precision and
signals/month per dataset.
env: DATA_FILE, N_WINDOWS
"""
import json, math, os, time
from pathlib import Path
from collections import Counter
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / os.environ.get("DATA_FILE", "eurusdz_1h.json")
N_WINDOWS = int(os.environ.get("N_WINDOWS", "4"))
WARMUP = 60
H_GRID = [3, 5, 10]
T_GRID = [0.5, 1.0]

payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([b[0] for b in bars], dtype=float)
opens = np.array([float(b[1]) for b in bars]); highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars]); closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars]); N = len(closes)
print(f"Bars: {N}")

def ema(arr, n):
    out = np.empty_like(arr, dtype=float); k = 2/(n+1); out[0] = arr[0]
    for i in range(1, len(arr)): out[i] = arr[i]*k + out[i-1]*(1-k)
    return out
ema5=ema(closes,5); ema20=ema(closes,20); ema50=ema(closes,50); ema200=ema(closes,200)
macd_line=ema(closes,12)-ema(closes,26); signal_line=ema(macd_line,9); macd_hist=macd_line-signal_line

def rsi_series(c, period=14):
    d=np.diff(c); g=np.where(d>0,d,0.0); l=np.where(d<0,-d,0.0)
    ag=np.zeros(len(c)); al=np.zeros(len(c)); ag[period]=g[:period].mean(); al[period]=l[:period].mean()
    for i in range(period+1,len(c)):
        ag[i]=(ag[i-1]*(period-1)+g[i-1])/period; al[i]=(al[i-1]*(period-1)+l[i-1])/period
    rs=np.divide(ag,al,out=np.full_like(ag,100.0),where=al!=0); rsi=100-(100/(1+rs)); rsi[:period]=50.0
    return rsi
rsi=rsi_series(closes)

def atr_series(h,l,c,period=14):
    tr=np.zeros(len(c)); tr[0]=h[0]-l[0]
    for i in range(1,len(c)): tr[i]=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
    a=np.zeros(len(c)); a[period-1]=tr[:period].mean()
    for i in range(period,len(c)): a[i]=(a[i-1]*(period-1)+tr[i])/period
    return a
atr=atr_series(highs,lows,closes); atr20=atr_series(highs,lows,closes,20)

vwap=np.zeros(N)
for i in range(N):
    s=max(0,i-19); vwap[i]=((highs[s:i+1]+lows[s:i+1]+closes[s:i+1])/3.0).mean()

def htf_ema_slope(nb, ep=10, sl=3):
    bucket=(times//(3600*nb)).astype(int); bkeys=[]; bcl=[]
    for i in range(N):
        if not bkeys or bkeys[-1]!=bucket[i]: bkeys.append(bucket[i]); bcl.append(closes[i])
        else: bcl[-1]=closes[i]
    bcl=np.array(bcl)
    if len(bcl)<ep+sl+1: return np.zeros(N)
    be=ema(bcl,ep); bs=np.zeros(len(bcl)); sc=atr[-1]+1e-9
    for k in range(sl,len(bcl)): bs[k]=(be[k]-be[k-sl])/sc
    bm={bkeys[k]:bs[k] for k in range(len(bkeys))}
    return np.array([bm.get(bucket[i],0.0) for i in range(N)])
htf4h=htf_ema_slope(4,10,3); htf1d=htf_ema_slope(24,10,3)

def swing_count(i, lb=10):
    hh=0
    for j in range(max(1,i-lb+1),i+1):
        if highs[j]>highs[j-1]: hh+=1
    return hh/lb
def eff_ratio(i,n=10):
    if i<n: return 0.0
    net=abs(closes[i]-closes[i-n]); path=np.abs(np.diff(closes[i-n:i+1])).sum()
    return net/path if path>0 else 0.0
def bb_width(i,n=20):
    if i<n: return 0.0
    w=closes[i-n+1:i+1]; return w.std()/(w.mean()+1e-9)

# Build features for all indices with enough history
all_idx = list(range(WARMUP, N-10))  # leave room for max H
F = np.zeros((len(all_idx), 44), dtype=float)
for row, i in enumerate(all_idx):
    a=atr[i] if atr[i]>0 else 1e-9
    r5=closes[i]-closes[i-5] if i>=5 else 0.0
    r5s=[np.sign(closes[j]-closes[j-1]) for j in range(max(1,i-4),i+1)]
    consistency=abs(sum(r5s))/len(r5s) if r5s else 0.0
    h=(times[i]%86400)//3600
    dow=int((times[i]//86400))%7
    lo100=max(0,i-99); atr_pct=float((atr[lo100:i+1]<=atr[i]).mean())
    rets=np.diff(closes[max(0,i-20):i+1])/closes[max(0,i-20):i]
    rv=(rets.std()/(a/closes[i]+1e-9)) if len(rets)>1 else 0.0
    lo50=max(0,i-49); rng=(highs[lo50:i+1].max()-lows[lo50:i+1].min())
    rpos=(closes[i]-lows[lo50:i+1].min())/rng if rng>0 else 0.5
    f=[
        (closes[i]-ema20[i])/a,(ema5[i]-ema20[i])/a,(ema20[i]-ema50[i])/a,
        (ema20[i]-ema20[i-5])/a if i>=5 else 0.0,(closes[i]-ema200[i])/a,
        macd_hist[i],macd_hist[i]-macd_hist[i-1] if i>=1 else 0.0,
        rsi[i],rsi[i]-rsi[i-3] if i>=3 else 0.0,a/closes[i],
        (atr[i]-atr[i-5])/a if i>=5 else 0.0,(closes[i]-closes[i-1])/a,
        (closes[i]-closes[i-3])/a if i>=3 else 0.0,r5/a,(closes[i]-opens[i])/a,
        (highs[i]-max(opens[i],closes[i]))/a,(min(opens[i],closes[i])-lows[i])/a,
        (closes[i]-vwap[i])/a,abs(ema5[i]-ema20[i])/a,htf4h[i],htf1d[i],
        eff_ratio(i,10),swing_count(i,10),rpos,bb_width(i,20),
        1.0 if (rsi[i]<rsi[i-1] and closes[i]>closes[i-1]) or (rsi[i]>rsi[i-1] and closes[i]<closes[i-1]) else 0.0,
        sum(1 for j in range(max(1,i-4),i+1) if closes[j]>closes[j-1])-2,
        math.sin(2*math.pi*h/24),math.cos(2*math.pi*h/24),
        volumes[i]/(volumes[max(0,i-19):i+1].mean()+1e-9),consistency,
        float(h),math.sin(4*math.pi*h/24),math.cos(4*math.pi*h/24),float(dow),
        atr_pct,rv,rpos,atr[i]/(atr20[i]+1e-9),
        (ema200[i]-ema200[i-5])/a if i>=5 else 0.0,
        math.sin(6*math.pi*h/24),math.cos(6*math.pi*h/24),
        math.sin(8*math.pi*h/24),math.cos(8*math.pi*h/24),
    ]
    F[row]=f
print("Feature matrix:", F.shape)

idx_pos={i:k for k,i in enumerate(all_idx)}
edges=[WARMUP+k*(N-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]
windows=[]
for k in range(N_WINDOWS):
    lo,hi=edges[k],edges[k+1]
    test=[i for i in all_idx if lo<=i<hi]
    windows.append((f"Win{k+1}",test,lo,hi))

def run(model_kind, H, T):
    # labels
    labels={}
    for i in all_idx:
        if i+H>=N: continue
        a=atr[i]
        if a<=0: continue
        fwd=(closes[i+H]-closes[i])/a
        labels[i]="long" if fwd>=T else ("short" if fwd<=-T else "flat")
    X = F[:, :31] if model_kind=="v2" else F
    y=np.array([labels[i] for i in all_idx])
    # accumulate micro stats across windows
    tp_l=n_l=tp_s=n_s=0; months=0.0
    for wname,test,lo,hi in windows:
        train=[i for i in all_idx if i<lo and i+H<N]
        test=[i for i in test if i+H<N]
        if len(train)<200:
            mid=lo+(hi-lo)//2
            train=[i for i in all_idx if lo<=i<mid and i+H<N]
            test=[i for i in all_idx if mid<=i<hi and i+H<N]
        if len(test)<50: continue
        xtr=X[[idx_pos[i] for i in train]]; ytr=np.array([labels[i] for i in train])
        xte=X[[idx_pos[i] for i in test]]; yte=np.array([labels[i] for i in test])
        pipe=Pipeline([("scaler",StandardScaler()),("clf",HistGradientBoostingClassifier(max_iter=150,random_state=42))])
        pipe.fit(xtr,ytr); probs=pipe.predict_proba(xte)
        classes=list(pipe.named_steps["clf"].classes_)
        for cls in ("long","short"):
            ci=classes.index(cls); ps=probs[:,ci]
            sel=ps>=0.5
            if cls=="long":
                n_l+=sel.sum(); tp_l+=(yte[sel]==cls).sum()
            else:
                n_s+=sel.sum(); tp_s+=(yte[sel]==cls).sum()
        months += (times[test[-1]]-times[test[0]])/(86400*30.44)
    return (tp_l/n_l if n_l else 0, n_l/months if months else 0,
            tp_s/n_s if n_s else 0, n_s/months if months else 0)

print(f"\n=== {DATA.name} ===")
print(f"{'model':5s} {'H':>3s} {'T':>4s} {'precL':>6s} {'sigL/mo':>8s} {'precS':>6s} {'sigS/mo':>8s}")
t0=time.time()
for mk in ("v2","v3"):
    for H in H_GRID:
        for T in T_GRID:
            pl, sl, ps, ss = run(mk, H, T)
            print(f"{mk:5s} {H:3d} {T:4.2f} {pl:6.1%} {sl:8.1f} {ps:6.1%} {ss:8.1f}", flush=True)
print("elapsed", round(time.time()-t0,1), "s")
