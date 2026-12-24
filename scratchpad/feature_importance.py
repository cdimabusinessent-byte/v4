"""Walk-forward feature importance + subset accuracy test."""
import json, sys
from pathlib import Path
import numpy as np
from sklearn.ensemble import RandomForestClassifier

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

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
matrix=compute_feature_matrix(opens,highs,lows,closes,volumes,times)
idxs=[i for i in range(MIN_BARS-1,n) if matrix[i] is not None]
X=np.array([matrix[i] for i in idxs],dtype=float)
pos={i:k for k,i in enumerate(idxs)}
labels={}
for i in idxs:
    if i+HORIZON<n and atr[i]>0:
        fwd=(closes[i+HORIZON]-closes[i])/atr[i]
        labels[i]="long" if fwd>=ATR_THRESHOLD else ("short" if fwd<=-ATR_THRESHOLD else "flat")
edges=[WARMUP + k*(n-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]

# 1) Average feature importance across walk-forward windows
imp_sum=np.zeros(len(FEATURE_NAMES))
nwin=0
for w in range(N_WINDOWS):
    lo,hi=edges[w],edges[w+1]
    train=[i for i in idxs if i<lo and i in labels]
    if len(train)<200:
        mid=lo+(hi-lo)//2; train=[i for i in idxs if lo<=i<mid and i in labels]
    Xtr=X[[pos[i] for i in train]]; ytr=np.array([labels[i] for i in train])
    model=RandomForestClassifier(n_estimators=300,max_depth=10,min_samples_leaf=30,random_state=42,n_jobs=-1)
    model.fit(Xtr,ytr)
    imp_sum+=model.feature_importances_; nwin+=1
avg=imp_sum/nwin
order=np.argsort(avg)[::-1]
print("=== Averaged feature importance (top to bottom) ===")
for rank,k in enumerate(order,1):
    print(f"{rank:2d}. {FEATURE_NAMES[k]:22s} {avg[k]:.4f}")
print()

# 2) Walk-forward accuracy for top-k subsets
def wf_accuracy(feature_subset):
    cols=[FEATURE_NAMES.index(f) for f in feature_subset]
    tot={"scored":0,"hit":0}
    for w in range(N_WINDOWS):
        lo,hi=edges[w],edges[w+1]
        test=[i for i in idxs if lo<=i<hi and i in labels]
        train=[i for i in idxs if i<lo and i in labels]
        if len(train)<200:
            mid=lo+(hi-lo)//2; train=[i for i in idxs if lo<=i<mid and i in labels]; test=[i for i in idxs if mid<=i<hi and i in labels]
        Xtr=X[[pos[i] for i in train]][:,cols]; ytr=np.array([labels[i] for i in train])
        Xte=X[[pos[i] for i in test]][:,cols]
        model=RandomForestClassifier(n_estimators=300,max_depth=10,min_samples_leaf=30,random_state=42,n_jobs=-1)
        model.fit(Xtr,ytr)
        proba=model.predict_proba(Xte); classes=[str(c) for c in model.classes_]
        li=classes.index("long") if "long" in classes else None
        si=classes.index("short") if "short" in classes else None
        for row,i in enumerate(test):
            lp=float(proba[row][li]) if li is not None else 0.0
            sp=float(proba[row][si]) if si is not None else 0.0
            conf=max(lp,sp)
            if conf<0.45: continue
            d="long" if lp>=sp else "short"
            fwd=(closes[i+HORIZON]-closes[i])/atr[i]
            ok=(fwd>=ATR_THRESHOLD) if d=="long" else (fwd<=-ATR_THRESHOLD)
            tot["scored"]+=1; tot["hit"]+=int(ok)
    acc=100.0*tot["hit"]/tot["scored"] if tot["scored"] else 0.0
    return tot["scored"],tot["hit"],acc

ranked=[FEATURE_NAMES[k] for k in order]
for k in [8,12,16,24,32,44]:
    sub=ranked[:k]
    sc,ht,acc=wf_accuracy(sub)
    print(f"top-{k:2d} features: signals={sc:5d} accurate={ht:5d} acc={acc:.2f}%")

