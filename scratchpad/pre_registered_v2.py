"""Walk-forward experiment: TP 1.0 / SL 0.5 (2R), isotonic calibration, calibrated abstention."""
import json, sys, time
from pathlib import Path
import numpy as np
from sklearn.ensemble import RandomForestClassifier, HistGradientBoostingClassifier
from sklearn.svm import SVC
from sklearn.neural_network import MLPClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.calibration import CalibratedClassifierCV
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS, compute_feature_matrix

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"
TP, SL, HOLD = 1.0, 0.5, 24
EMBARGO = 24
N_WINDOWS = 4
WARMUP = 60

payload = json.loads(DATA.read_text()); bars = payload["bars"]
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
idxs=[i for i in range(MIN_BARS-1, n-HOLD) if matrix[i] is not None]
X=np.array([matrix[i] for i in idxs],dtype=float)
pos={i:k for k,i in enumerate(idxs)}
print(f"rows={len(idxs)} features={X.shape[1]} bars={n}", flush=True)

def barrier_outcome(i):
    a=atr[i]; entry=closes[i]
    long_win=False; short_win=False
    for j in range(i+1, min(n, i+HOLD+1)):
        if lows[j] <= entry-SL*a: break
        if highs[j] >= entry+TP*a: long_win=True; break
    for j in range(i+1, min(n, i+HOLD+1)):
        if highs[j] >= entry+SL*a: break
        if lows[j] <= entry-TP*a: short_win=True; break
    if long_win and not short_win: return "long"
    if short_win and not long_win: return "short"
    return "flat"

def simulate(i, direction, cost_bps):
    a=atr[i]; entry=closes[i]; cost=entry*cost_bps/10000.0
    if direction=="long":
        tp_px=entry+TP*a; sl_px=entry-SL*a
        for j in range(i+1, min(n, i+HOLD+1)):
            if lows[j] <= sl_px: return (sl_px-entry)-cost
            if highs[j] >= tp_px: return (tp_px-entry)-cost
        return (closes[min(n-1,i+HOLD)]-entry)-cost
    else:
        tp_px=entry-TP*a; sl_px=entry+SL*a
        for j in range(i+1, min(n, i+HOLD+1)):
            if highs[j] >= sl_px: return (entry-sl_px)-cost
            if lows[j] <= tp_px: return (entry-tp_px)-cost
        return (entry-closes[min(n-1,i+HOLD)])-cost

def net_expectancy(indices, directions, cost_bps):
    if not indices: return {"n":0,"wins":0,"losses":0,"win_rate":0.0,"expectancy_atr":0.0,"expectancy_pips":0.0,"profit_factor":0.0,"max_drawdown_price":0.0,"total_pnl_price":0.0}
    pnls=np.array([simulate(i,d,cost_bps) for i,d in zip(indices,directions)])
    wins=int((pnls>0).sum()); losses=int((pnls<=0).sum())
    atrs=np.array([atr[i] for i in indices])
    pnl_atr=pnls/np.where(atrs>0,atrs,1.0)
    gp=pnls[pnls>0].sum() if (pnls>0).any() else 0.0
    gl=abs(pnls[pnls<=0].sum()) if (pnls<=0).any() else 1e-9
    pf=gp/gl if gl>0 else float("inf")
    cum=np.cumsum(pnls); dd=float((cum-np.maximum.accumulate(cum)).min()) if len(cum) else 0.0
    return {"n":len(pnls),"wins":wins,"losses":losses,"win_rate":float(wins/len(pnls)),
        "expectancy_atr":float(pnl_atr.mean()),"expectancy_pips":float((pnls/1e-4).mean()),
        "profit_factor":float(pf),"max_drawdown_price":dd,"total_pnl_price":float(pnls.sum())}

edges=[WARMUP + k*(n-WARMUP)//N_WINDOWS for k in range(N_WINDOWS+1)]

def make_base(name):
    if name=="RF": return RandomForestClassifier(n_estimators=300,max_depth=10,min_samples_leaf=30,random_state=42,n_jobs=-1)
    if name=="HGB": return HistGradientBoostingClassifier(max_iter=300,learning_rate=0.05,l2_regularization=1.0,random_state=42)
    if name=="SVM": return Pipeline([("sc",StandardScaler()),("svc",SVC(kernel="rbf",C=1.0,gamma="scale",probability=True,class_weight="balanced",random_state=42))])
    if name=="MLP": return Pipeline([("sc",StandardScaler()),("mlp",MLPClassifier(hidden_layer_sizes=(64,32),max_iter=500,random_state=42))])
    if name=="LR": return Pipeline([("sc",StandardScaler()),("lr",LogisticRegression(max_iter=500,class_weight="balanced",random_state=42))])

def probs(model, X):
    p=model.predict_proba(X)
    classes=[str(c) for c in model.classes_]
    li=classes.index("long") if "long" in classes else None
    si=classes.index("short") if "short" in classes else None
    long_p = p[:,li] if li is not None else np.zeros(len(X))
    short_p = p[:,si] if si is not None else np.zeros(len(X))
    return long_p, short_p

def tune_threshold(long_p, short_p, idx_list, cost_bps):
    best=None
    for th in np.arange(0.30, 0.71, 0.01):
        sel=[]; dirs=[]
        for i,lp,sp in zip(idx_list,long_p,short_p):
            if max(lp,sp) < th: continue
            sel.append(i); dirs.append("long" if lp>=sp else "short")
        if len(sel) < 10: continue
        res=net_expectancy(sel,dirs,cost_bps)
        key=(res["expectancy_atr"], len(sel))
        if best is None or key > best[0]:
            best=(key, th, res, sel, dirs)
    if best is None: return 0.5, None, None, None
    return best[1], best[2], best[3], best[4]

# Accumulate OOS predictions across windows
oos={m:{"idx":[],"dir":[],"prob":[]} for m in ["RF","HGB","SVM","MLP","LR"]}

for w in range(N_WINDOWS):
    lo,hi=edges[w],edges[w+1]
    test_ids=[i for i in idxs if lo<=i<hi]
    train_ids=[i for i in idxs if i < lo-EMBARGO]
    if len(train_ids) < 200:
        mid=(lo+hi)//2
        train_ids=[i for i in idxs if lo <= i < mid-EMBARGO]
        test_ids=[i for i in idxs if mid+EMBARGO <= i < hi]
    # split train into fit (80%) and calib (20%)
    cut=int(0.8*len(train_ids))
    fit_ids=train_ids[:cut]; calib_ids=train_ids[cut:]
    # embargo between fit and calib
    if len(calib_ids)>0 and len(fit_ids)>0:
        last_fit=fit_ids[-1]; calib_ids=[i for i in calib_ids if i > last_fit+EMBARGO]
    print(f"\nWin{w+1}: train={len(train_ids)} fit={len(fit_ids)} calib={len(calib_ids)} test={len(test_ids)}", flush=True)
    Xfit=X[[pos[i] for i in fit_ids]]; yfit=np.array([barrier_outcome(i) for i in fit_ids])
    Xcal=X[[pos[i] for i in calib_ids]]; ycal=np.array([barrier_outcome(i) for i in calib_ids])
    Xte=X[[pos[i] for i in test_ids]]
    for name in ["RF","HGB","SVM","MLP","LR"]:
        t0=time.time()
        base=make_base(name)
        if name=="SVM" and len(Xfit)>8000:
            rng=np.random.default_rng(42); sel=rng.choice(len(Xfit),8000,replace=False)
            base.fit(Xfit[sel], yfit[sel])
        else:
            base.fit(Xfit, yfit)
        # isotonic calibration on calib set
        cal=CalibratedClassifierCV(base, method="isotonic", cv="prefit")
        cal.fit(Xcal, ycal)
        lp_cal,sp_cal=probs(cal, Xcal)
        lp_te,sp_te=probs(cal, Xte)
        # tune threshold on calib at 1 bp
        th,va_res,sel_cal,dirs_cal=tune_threshold(lp_cal,sp_cal,calib_ids,1.0)
        # apply to test
        sel_te=[]; dirs_te=[]
        for i,lp,sp in zip(test_ids,lp_te,sp_te):
            if max(lp,sp) < th: continue
            sel_te.append(i); dirs_te.append("long" if lp>=sp else "short")
        oos[name]["idx"].extend(sel_te)
        oos[name]["dir"].extend(dirs_te)
        print(f"  {name}: thr={th:.2f} calib_n={len(calib_ids)} test_sig={len(sel_te)} ({time.time()-t0:.1f}s)", flush=True)

# Aggregate OOS results
print("\n===== AGGREGATE OOS (walk-forward, 2R target) =====")
print(f"{'model':6s} {'sig':>6s} {'winrate':>8s} {'exp_atr_1bp':>12s} {'exp_atr_8bp':>12s} {'pf_1bp':>7s} {'maxdd_1bp':>10s}")
summary={}
for name in ["RF","HGB","SVM","MLP","LR"]:
    res1=net_expectancy(oos[name]["idx"], oos[name]["dir"], 1.0)
    res8=net_expectancy(oos[name]["idx"], oos[name]["dir"], 8.0)
    summary[name]={"1bp":res1,"8bp":res8}
    print(f"{name:6s} {res1['n']:6d} {res1['win_rate']:8.3f} {res1['expectancy_atr']:12.4f} {res8['expectancy_atr']:12.4f} {res1['profit_factor']:7.3f} {res1['max_drawdown_price']:10.4f}")

# EMA session baseline OOS
ema5=None
def ema(vals,p):
    out=[0.0]*n; out[0]=vals[0]; alpha=2/(p+1)
    for i in range(1,n): out[i]=vals[i]*alpha+out[i-1]*(1-alpha)
    return out
ema5=ema(closes,5); ema20=ema(closes,20)
oos_idx=[]; oos_dir=[]
for w in range(N_WINDOWS):
    lo,hi=edges[w],edges[w+1]
    for i in idxs:
        if not (lo<=i<hi): continue
        if not (7<=int(times[i]%86400)//3600<=16): continue
        oos_idx.append(i); oos_dir.append("long" if ema5[i]>ema20[i] else "short")
res1=net_expectancy(oos_idx,oos_dir,1.0); res8=net_expectancy(oos_idx,oos_dir,8.0)
summary["EMA_session"]={"1bp":res1,"8bp":res8}
print(f"{'EMA_s':6s} {res1['n']:6d} {res1['win_rate']:8.3f} {res1['expectancy_atr']:12.4f} {res8['expectancy_atr']:12.4f} {res1['profit_factor']:7.3f} {res1['max_drawdown_price']:10.4f}")

out=ROOT/"scratchpad"/"pre_registered_v2_results.json"
out.write_text(json.dumps(summary,indent=2,default=str))
print("\nsaved",out,flush=True)
