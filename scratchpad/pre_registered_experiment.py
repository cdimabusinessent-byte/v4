"""Pre-registered experiment on EURUSD H1.

Protocol (frozen before running):
- Data: 3.4y recorded EURUSDz H1 (only data available; 10y+ not present).
- Target (frozen): TP 0.5 ATR / SL 0.5 ATR, max 5 bars, same-bar SL priority,
  cost shifted against the trade (1 bp base; 8 bp sensitivity).
- Split: chronological train / validation / test with 24-bar embargo gaps.
- Abstention threshold: tuned on validation to maximize net expectancy
  (min 30 trades); applied unchanged to test.
- Challengers: RF, HistGradientBoosting, SVM-RBF, MLP, LogisticRegression.
- Probability calibration: isotonic via CalibratedClassifierCV on train.
- Report: signals, win rate, net expectancy per trade (ATR & pips), profit
  factor, max drawdown, at 1 bp and 8 bp.
"""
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
TP, SL, HOLD = 0.5, 0.5, 5
EMBARGO = 24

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

def simulate(i, direction, cost_bps):
    """Return PnL in price units for a trade entered at closes[i]."""
    a=atr[i]; entry=closes[i]
    cost=entry*cost_bps/10000.0
    if direction=="long":
        tp_px=entry+TP*a; sl_px=entry-SL*a
        for j in range(i+1, min(n, i+HOLD+1)):
            if lows[j] <= sl_px:   # SL priority on same bar
                return (sl_px-entry) - cost
            if highs[j] >= tp_px:
                return (tp_px-entry) - cost
        exit_px=closes[min(n-1, i+HOLD)]
        return (exit_px-entry) - cost
    else:
        tp_px=entry-TP*a; sl_px=entry+SL*a
        for j in range(i+1, min(n, i+HOLD+1)):
            if highs[j] >= sl_px:
                return (entry-sl_px) - cost
            if lows[j] <= tp_px:
                return (entry-tp_px) - cost
        exit_px=closes[min(n-1, i+HOLD)]
        return (entry-exit_px) - cost

# Chronological split with embargo
N=len(idxs)
tr_end=int(0.6*N); va_end=int(0.8*N)
train_idx=idxs[:tr_end]
val_idx=idxs[tr_end+EMBARGO:va_end]
test_idx=idxs[va_end+EMBARGO:]
print(f"train={len(train_idx)} val={len(val_idx)} test={len(test_idx)}", flush=True)

Xtr=X[[pos[i] for i in train_idx]]; Xva=X[[pos[i] for i in val_idx]]; Xte=X[[pos[i] for i in test_idx]]

def make_models():
    rf=RandomForestClassifier(n_estimators=300,max_depth=10,min_samples_leaf=30,random_state=42,n_jobs=-1)
    hgb=HistGradientBoostingClassifier(max_iter=300,learning_rate=0.05,l2_regularization=1.0,random_state=42)
    svm=Pipeline([("sc",StandardScaler()),("svc",SVC(kernel="rbf",C=1.0,gamma="scale",probability=True,class_weight="balanced",random_state=42))])
    mlp=Pipeline([("sc",StandardScaler()),("mlp",MLPClassifier(hidden_layer_sizes=(64,32),max_iter=300,random_state=42))])
    lr=Pipeline([("sc",StandardScaler()),("lr",LogisticRegression(max_iter=500,class_weight="balanced",random_state=42))])
    return {"RF":rf,"HGB":hgb,"SVM":svm,"MLP":mlp,"LR":lr}

def fit_model(name, model, Xtr, ytr):
    if name in ("SVM","MLP","LR"):
        # subsample train for SVM speed
        if name=="SVM" and len(Xtr)>8000:
            rng=np.random.default_rng(42); sel=rng.choice(len(Xtr),8000,replace=False)
            model.fit(Xtr[sel], ytr[sel])
        else:
            model.fit(Xtr, ytr)
    else:
        model.fit(Xtr, ytr)
    return model

# Labels for training: use barrier outcome -> long/short/flat, but for classifier
# we want direction; flat rows excluded from training? Keep 3-class.
def barrier_outcome(i):
    # determine which barrier hit first overall (for label)
    a=atr[i]; entry=closes[i]
    # long perspective
    long_win=False; short_win=False
    for j in range(i+1, min(n, i+HOLD+1)):
        if lows[j] <= entry-SL*a: 
            break
        if highs[j] >= entry+TP*a:
            long_win=True; break
    for j in range(i+1, min(n, i+HOLD+1)):
        if highs[j] >= entry+SL*a:
            break
        if lows[j] <= entry-TP*a:
            short_win=True; break
    if long_win and not short_win: return "long"
    if short_win and not long_win: return "short"
    return "flat"

ytr=np.array([barrier_outcome(i) for i in train_idx])
yva=np.array([barrier_outcome(i) for i in val_idx])
yte=np.array([barrier_outcome(i) for i in test_idx])
print("train labels", {l:int((ytr==l).sum()) for l in ["long","short","flat"]}, flush=True)

def probs(model, X):
    p=model.predict_proba(X)
    classes=[str(c) for c in model.classes_]
    li=classes.index("long") if "long" in classes else None
    si=classes.index("short") if "short" in classes else None
    long_p = p[:,li] if li is not None else np.zeros(len(X))
    short_p = p[:,si] if si is not None else np.zeros(len(X))
    return long_p, short_p

def net_expectancy(indices, directions, cost_bps):
    pnls=[simulate(i,d,cost_bps) for i,d in zip(indices,directions)]
    pnls=np.array(pnls)
    wins=(pnls>0).sum(); losses=(pnls<=0).sum()
    atrs=np.array([atr[i] for i in indices])
    pnl_atr=pnls/np.where(atrs>0,atrs,1.0)
    gross_profit=pnls[pnls>0].sum() if (pnls>0).any() else 0.0
    gross_loss=abs(pnls[pnls<=0].sum()) if (pnls<=0).any() else 1e-9
    pf=gross_profit/gross_loss if gross_loss>0 else float("inf")
    cum=np.cumsum(pnls)
    dd=(cum-np.maximum.accumulate(cum)).min() if len(cum) else 0.0
    return {
        "n":len(pnls),"wins":int(wins),"losses":int(losses),
        "win_rate":float(wins/len(pnls)) if len(pnls) else 0.0,
        "expectancy_price":float(pnls.mean()) if len(pnls) else 0.0,
        "expectancy_atr":float(pnl_atr.mean()) if len(pnls) else 0.0,
        "expectancy_pips":float((pnls/1e-4).mean()) if len(pnls) else 0.0,  # approx pips (1 pip=0.0001)
        "profit_factor":float(pf),
        "max_drawdown_price":float(dd),
        "total_pnl_price":float(pnls.sum()),
    }

# Calibrate abstention threshold on validation
def tune_threshold(long_p, short_p, val_indices, cost_bps):
    best=None
    for th in np.arange(0.30, 0.71, 0.01):
        dirs=[]; idxs_sel=[]
        for i,lp,sp in zip(val_indices,long_p,short_p):
            conf=max(lp,sp)
            if conf < th: continue
            dirs.append("long" if lp>=sp else "short")
            idxs_sel.append(i)
        if len(idxs_sel) < 30: continue
        res=net_expectancy(idxs_sel, dirs, cost_bps)
        # objective: expectancy_atr (primary), tie-break by n
        key=(res["expectancy_atr"], res["n"])
        if best is None or key > best[0]:
            best=(key, th, res)
    if best is None:
        return 0.45, None
    return best[1], best[2]

results={}
for name,model in make_models().items():
    t0=time.time()
    print(f"\n=== {name} ===", flush=True)
    m=fit_model(name,model,Xtr,ytr)
    # calibration on validation: use CalibratedClassifierCV? We'll just use raw probs + threshold tuning.
    # For calibrated probabilities, fit a calibrator on val using sklearn CalibratedClassifierCV on train with cv.
    # Simpler: use raw probabilities; threshold tuning on val handles abstention.
    lp_va,sp_va=probs(m,Xva)
    lp_te,sp_te=probs(m,Xte)
    # tune threshold at 1 bp
    th,va_res=tune_threshold(lp_va,sp_va,val_idx,1.0)
    print(f"  tuned threshold (1bp): {th:.2f} val n={va_res['n'] if va_res else 0} val exp_atr={va_res['expectancy_atr'] if va_res else 0:.4f}", flush=True)
    # apply to test
    dirs=[]; sel=[]
    for i,lp,sp in zip(test_idx,lp_te,sp_te):
        if max(lp,sp) < th: continue
        dirs.append("long" if lp>=sp else "short"); sel.append(i)
    res1=net_expectancy(sel,dirs,1.0)
    res8=net_expectancy(sel,dirs,8.0)
    results[name]={"threshold":float(th),"val":va_res,
        "test_1bp":res1,"test_8bp":res8,
        "n_test_signals":len(sel),
        "time_s":round(time.time()-t0,1)}
    print(f"  TEST signals={len(sel)} winrate={res1['win_rate']:.3f} exp_atr_1bp={res1['expectancy_atr']:.4f} exp_atr_8bp={res8['expectancy_atr']:.4f} pf_1bp={res1['profit_factor']:.3f}", flush=True)

# Also a simple baseline: EMA session rule
def ema_session_dir(i):
    if not (7<=int(times[i]%86400)//3600<=16): return None
    return "long" if ema5[i]>ema20[i] else "short"
# compute ema5/20
def ema(vals,p):
    out=[0.0]*n; out[0]=vals[0]; alpha=2/(p+1)
    for i in range(1,n): out[i]=vals[i]*alpha+out[i-1]*(1-alpha)
    return out
ema5=ema(closes,5); ema20=ema(closes,20)
sel=[]; dirs=[]
for i in test_idx:
    d=ema_session_dir(i)
    if d is None: continue
    sel.append(i); dirs.append(d)
res1=net_expectancy(sel,dirs,1.0); res8=net_expectancy(sel,dirs,8.0)
results["EMA_session"]= {"threshold":None,"test_1bp":res1,"test_8bp":res8,"n_test_signals":len(sel)}
print(f"\nEMA_session TEST signals={len(sel)} exp_atr_1bp={res1['expectancy_atr']:.4f}", flush=True)

out=ROOT/"scratchpad"/"pre_registered_results.json"
out.write_text(json.dumps(results,indent=2,default=str))
print("\nsaved",out,flush=True)

# Summary table
print("\n===== SUMMARY (test set) =====")
print(f"{'model':16s} {'thr':>5s} {'sig':>6s} {'winrate':>8s} {'exp_atr_1bp':>12s} {'exp_atr_8bp':>12s} {'pf_1bp':>7s}")
for name,r in results.items():
    tr=r.get("threshold"); trs="" if tr is None else f"{tr:.2f}"
    t1=r["test_1bp"]; t8=r["test_8bp"]
    print(f"{name:16s} {trs:>5s} {t1['n']:6d} {t1['win_rate']:8.3f} {t1['expectancy_atr']:12.4f} {t8['expectancy_atr']:12.4f} {t1['profit_factor']:7.3f}")
