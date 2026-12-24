"""v2 features + labels on the LONGER EURUSDz H1 data (21,000 bars, 3.4 years).
Computes labels in-memory (H=5, 0.5 ATR) and runs walk-forward over 6 windows.
"""
import json, math, os
import numpy as np
from pathlib import Path
from collections import Counter
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / os.environ.get("DATA_FILE", "eurusdz_1h.json")
N_WINDOWS = int(os.environ.get("N_WINDOWS", "6"))
HORIZON = 5
THRESHOLD_ATR = 0.5
WARMUP = 60

payload = json.loads(DATA.read_text())
bars = payload["bars"]
times = np.array([b[0] for b in bars], dtype=float)
opens = np.array([float(b[1]) for b in bars])
highs = np.array([float(b[2]) for b in bars])
lows = np.array([float(b[3]) for b in bars])
closes = np.array([float(b[4]) for b in bars])
volumes = np.array([float(b[5]) for b in bars])
N = len(closes)
print("Bars:", N)

def ema(arr, n):
    out = np.empty_like(arr, dtype=float)
    k = 2/(n+1); out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = arr[i]*k + out[i-1]*(1-k)
    return out

ema5=ema(closes,5); ema20=ema(closes,20); ema50=ema(closes,50); ema200=ema(closes,200)
macd_line=ema(closes,12)-ema(closes,26); signal_line=ema(macd_line,9); macd_hist=macd_line-signal_line

def rsi_series(closes, period=14):
    d=np.diff(closes); gains=np.where(d>0,d,0.0); losses=np.where(d<0,-d,0.0)
    ag=np.zeros(len(closes)); al=np.zeros(len(closes))
    ag[period]=gains[:period].mean(); al[period]=losses[:period].mean()
    for i in range(period+1,len(closes)):
        ag[i]=(ag[i-1]*(period-1)+gains[i-1])/period
        al[i]=(al[i-1]*(period-1)+losses[i-1])/period
    rs=np.divide(ag,al,out=np.full_like(ag,100.0),where=al!=0)
    rsi=100-(100/(1+rs)); rsi[:period]=50.0
    return rsi
rsi=rsi_series(closes)

def atr_series(highs, lows, closes, period=14):
    tr=np.zeros(len(closes)); tr[0]=highs[0]-lows[0]
    for i in range(1,len(closes)):
        tr[i]=max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1]))
    atr=np.zeros(len(closes)); atr[period-1]=tr[:period].mean()
    for i in range(period,len(closes)):
        atr[i]=(atr[i-1]*(period-1)+tr[i])/period
    return atr
atr=atr_series(highs,lows,closes)

vwap=np.zeros(N)
for i in range(N):
    s=max(0,i-19); vwap[i]=((highs[s:i+1]+lows[s:i+1]+closes[s:i+1])/3.0).mean()

def htf_ema_slope(n_bars_per_bucket, ema_period=10, slope_lag=3):
    bucket=(times//(3600*n_bars_per_bucket)).astype(int)
    bkeys=[]; bcloses=[]
    for i in range(N):
        if not bkeys or bkeys[-1]!=bucket[i]:
            bkeys.append(bucket[i]); bcloses.append(closes[i])
        else:
            bcloses[-1]=closes[i]
    bcloses=np.array(bcloses)
    if len(bcloses)<ema_period+slope_lag+1: return np.zeros(N)
    bema=ema(bcloses,ema_period)
    bslope=np.zeros(len(bcloses))
    scale=atr[-1]+1e-9
    for k in range(slope_lag,len(bcloses)):
        bslope[k]=(bema[k]-bema[k-slope_lag])/scale
    bmap={bkeys[k]:bslope[k] for k in range(len(bkeys))}
    return np.array([bmap.get(bucket[i],0.0) for i in range(N)])
htf4h=htf_ema_slope(4,10,3); htf1d=htf_ema_slope(24,10,3)

# labels
labels_map={}
for i in range(WARMUP, N-HORIZON):
    a=atr[i]
    if a<=0: continue
    fwd=(closes[i+HORIZON]-closes[i])/a
    labels_map[i]="long" if fwd>=THRESHOLD_ATR else ("short" if fwd<=-THRESHOLD_ATR else "flat")
print("Labelled:", len(labels_map), Counter(labels_map.values()))

def swing_count(i, lookback=10):
    hh=0
    for j in range(max(1,i-lookback+1),i+1):
        if highs[j]>highs[j-1]: hh+=1
    return hh/lookback

def efficiency_ratio(i,n=10):
    if i<n: return 0.0
    net=abs(closes[i]-closes[i-n]); path=np.abs(np.diff(closes[i-n:i+1])).sum()
    return net/path if path>0 else 0.0

def bb_width(i,n=20):
    if i<n: return 0.0
    w=closes[i-n+1:i+1]; return w.std()/(w.mean()+1e-9)

idxs=sorted(labels_map.keys())
feature_names=[
    "dist_ema20","ema5-ema20","ema20-ema50","ema20_slope5","ema200_dist",
    "macd_hist","hist_change","rsi","rsi_change3","vol_ratio","vol_change5",
    "ret1","ret3","ret5","body","upper_wick","lower_wick","dist_vwap","trend_str",
    "htf4h_slope","htf1d_slope","efficiency10","swing_hh10","price_pct20","bb_width20",
    "rsi_div","consec_dir","hour_sin","hour_cos","vol_ratio20","ret_sign_consistency5",
]
Xall=[]
for i in idxs:
    a=atr[i] if atr[i]>0 else 1e-9
    r5=closes[i]-closes[i-5] if i>=5 else 0.0
    r5s=[np.sign(closes[j]-closes[j-1]) for j in range(max(1,i-4),i+1)]
    consistency=abs(sum(r5s))/len(r5s) if r5s else 0.0
    hour=(times[i]%86400)//3600
    f=[
        (closes[i]-ema20[i])/a,(ema5[i]-ema20[i])/a,(ema20[i]-ema50[i])/a,
        (ema20[i]-ema20[i-5])/a if i>=5 else 0.0,(closes[i]-ema200[i])/a,
        macd_hist[i],macd_hist[i]-macd_hist[i-1] if i>=1 else 0.0,
        rsi[i],rsi[i]-rsi[i-3] if i>=3 else 0.0,a/closes[i],
        (atr[i]-atr[i-5])/a if i>=5 else 0.0,(closes[i]-closes[i-1])/a,
        (closes[i]-closes[i-3])/a if i>=3 else 0.0,r5/a,(closes[i]-opens[i])/a,
        (highs[i]-max(opens[i],closes[i]))/a,(min(opens[i],closes[i])-lows[i])/a,
        (closes[i]-vwap[i])/a,abs(ema5[i]-ema20[i])/a,htf4h[i],htf1d[i],
        efficiency_ratio(i,10),swing_count(i,10),
        (closes[i]-lows[max(0,i-19):i+1].min())/(highs[max(0,i-19):i+1].max()-lows[max(0,i-19):i+1].min()+1e-9),
        bb_width(i,20),
        1.0 if (rsi[i]<rsi[i-1] and closes[i]>closes[i-1]) or (rsi[i]>rsi[i-1] and closes[i]<closes[i-1]) else 0.0,
        sum(1 for j in range(max(1,i-4),i+1) if closes[j]>closes[j-1])-2,
        math.sin(2*math.pi*hour/24),math.cos(2*math.pi*hour/24),
        volumes[i]/(volumes[max(0,i-19):i+1].mean()+1e-9),consistency,
    ]
    Xall.append(f)
X=np.array(Xall,dtype=float); y=np.array([labels_map[i] for i in idxs])
idx_pos={i:k for k,i in enumerate(idxs)}
def get_Xy(sub):
    pos=[idx_pos[i] for i in sub]; return X[pos],y[pos]

# N windows over the history
edges=[WARMUP + k*(N-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]
windows=[]
for k in range(N_WINDOWS):
    lo,hi=edges[k],edges[k+1]
    test=[i for i in idxs if lo<=i<hi]
    windows.append((f"Win{k+1} {lo}-{hi}", test, lo, hi))

for model_name, model in [("RandomForest",RandomForestClassifier(n_estimators=200,class_weight="balanced",random_state=42,n_jobs=-1)),
                          ("GradientBoosting",GradientBoostingClassifier(n_estimators=150,max_depth=3,learning_rate=0.05,random_state=42))]:
    print(f"\n========== {model_name} ==========")
    for wname,test_set,lo,hi in windows:
        # clean split: train on all labelled bars before the test window start
        train_set=[i for i in idxs if i < lo]
        if len(train_set)<200:
            # first window: split it internally
            mid=lo+(hi-lo)//2
            train_set=[i for i in idxs if lo<=i<mid]
            test_set=[i for i in idxs if mid<=i<hi]
        Xtr,ytr=get_Xy(train_set); Xte,yte=get_Xy(test_set)
        if len(Xte)<50: continue
        pipe=Pipeline([("scaler",StandardScaler()),("clf",model)])
        pipe.fit(Xtr,ytr); pred=pipe.predict(Xte)
        overall=(pred==yte).mean()
        base=Counter(yte).most_common(1)[0][1]/len(yte)
        parts=[]
        for cls in ["long","short"]:
            m=pred==cls
            if m.sum()>0:
                parts.append(f"{cls}: n={m.sum()} prec={(yte[m]==cls).sum()/m.sum():.1%}")
        print(f"  {wname}: overall={overall:.1%} (base={base:.1%}) | "+" | ".join(parts))
        # threshold for short
        probs=pipe.predict_proba(Xte); classes=list(pipe.named_steps['clf'].classes_)
        for cls in ["long","short"]:
            ci=classes.index(cls)
            for th in (0.5,0.6,0.7):
                m=probs[:,ci]>=th
                if m.sum()>=20:
                    print(f"      {cls} p>={th}: n={m.sum():4d} prec={(yte[m]==cls).sum()/m.sum():.1%}")
