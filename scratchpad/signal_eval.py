"""Stage 1 evaluation: precision of candidate trend features.

Loads labels.json, computes each feature at each bar, reports precision for
long and short signals across the full data and 3 walk-forward windows.
"""
import json, math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
LAB = ROOT / "scratchpad" / "labels.json"

payload = json.loads(DATA.read_text())
bars = payload["bars"]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
opens = [float(b[1]) for b in bars]

labdata = json.loads(LAB.read_text())
H = labdata["horizon"]
labels = {l["idx"]: l["label"] for l in labdata["labels"]}
valid_idx = sorted(labels.keys())

def ema(series, n):
    if len(series) < n:
        return None
    k = 2 / (n + 1)
    v = series[0]
    for x in series[1:]:
        v = x * k + v * (1 - k)
    return v

def atr_at(i, period=14):
    trs = []
    for j in range(max(1, i - period + 1), i + 1):
        tr = max(highs[j] - lows[j],
                abs(highs[j] - closes[j-1]),
                abs(lows[j] - closes[j-1]))
        trs.append(tr)
    return sum(trs) / len(trs) if trs else None

def rsi_at(i, period=14):
    gains = []; losses = []
    for j in range(i - period + 1, i + 1):
        if j < 1: continue
        d = closes[j] - closes[j-1]
        if d >= 0: gains.append(d); losses.append(0.0)
        else: gains.append(0.0); losses.append(-d)
    ag = sum(gains)/period; al = sum(losses)/period
    if al == 0: return 100.0
    rs = ag/al
    return 100 - (100/(1+rs))

def adx_di_at(i, period=14):
    # simplified: use last period bars
    start = max(1, i - period + 1)
    plus_dm = minus_dm = tr_sum = 0.0
    for j in range(start, i + 1):
        up = highs[j] - highs[j-1]
        down = lows[j-1] - lows[j]
        pdm = up if (up > down and up > 0) else 0.0
        mdm = down if (down > up and down > 0) else 0.0
        tr = max(highs[j]-lows[j], abs(highs[j]-closes[j-1]), abs(lows[j]-closes[j-1]))
        plus_dm += pdm; minus_dm += mdm; tr_sum += tr
    if tr_sum == 0: return 0, 0, 0
    plus_di = 100*plus_dm/tr_sum
    minus_di = 100*minus_dm/tr_sum
    dx = 100*abs(plus_di-minus_di)/(plus_di+minus_di) if (plus_di+minus_di)>0 else 0
    return dx, plus_di, minus_di

def vwap_at(i, period=20):
    start = max(0, i - period + 1)
    num = den = 0.0
    for j in range(start, i+1):
        tp = (highs[j]+lows[j]+closes[j])/3.0
        w = max(0.0, 1.0)  # volume not available reliably; use 1
        num += tp*w; den += w
    return num/den if den>0 else closes[i]

def macd_hist_at(i):
    # compute ema12, ema26, signal9 over closes[:i+1]
    def ema_series(vals, n):
        k = 2/(n+1); v = vals[0]; out=[v]
        for x in vals[1:]:
            v = x*k + v*(1-k); out.append(v)
        return out
    c = closes[:i+1]
    if len(c) < 26: return 0.0, 0.0
    e12 = ema_series(c, 12); e26 = ema_series(c, 26)
    macd = [a-b for a,b in zip(e12,e26)]
    sig = ema_series(macd, 9)
    hist = macd[-1]-sig[-1]
    prev = (macd[-2]-sig[-2]) if len(macd)>=2 else 0.0
    return hist, prev

# feature functions: given i, return ("long"/"short"/None)
def f_ema_cross(i):
    e5 = ema(closes[max(0,i-30):i+1], 5)
    e20 = ema(closes[max(0,i-30):i+1], 20)
    e5p = ema(closes[max(0,i-31):i], 5) if i>0 else None
    if e5 is None or e20 is None or e5p is None: return None
    if e5 > e20 and e5 > e5p: return "long"
    if e5 < e20 and e5 < e5p: return "short"
    return None

def f_macd(i):
    h, hp = macd_hist_at(i)
    if h > 0 and h > hp: return "long"
    if h < 0 and h < hp: return "short"
    return None

def f_rsi(i):
    r = rsi_at(i)
    if r > 55: return "long"
    if r < 45: return "short"
    return None

def f_adx(i):
    adx, pdi, mdi = adx_di_at(i)
    if adx < 20: return None
    if pdi > mdi: return "long"
    if mdi > pdi: return "short"
    return None

def f_hh_ll(i):
    window = closes[max(0,i-5):i]
    if not window: return None
    if closes[i] > max(window): return "long"
    if closes[i] < min(window): return "short"
    return None

def f_mom5(i):
    if i < 5: return None
    if closes[i] > closes[i-5]: return "long"
    if closes[i] < closes[i-5]: return "short"
    return None

def f_body(i):
    a = atr_at(i)
    if a is None or a==0: return None
    body = closes[i]-opens[i]
    if body > 0.5*a: return "long"
    if body < -0.5*a: return "short"
    return None

def f_price_vwap(i):
    v = vwap_at(i)
    if closes[i] > v: return "long"
    if closes[i] < v: return "short"
    return None

FEATURES = {
    "ema_cross": f_ema_cross,
    "macd": f_macd,
    "rsi": f_rsi,
    "adx_di": f_adx,
    "hh_ll": f_hh_ll,
    "mom5": f_mom5,
    "body": f_body,
    "price_vwap": f_price_vwap,
}

# combos
def make_combo(fns):
    def fn(i):
        res = [f(i) for f in fns]
        if any(r is None for r in res): return None
        if len(set(res)) == 1: return res[0]
        return None
    return fn

FEATURES["ema+adx"] = make_combo([f_ema_cross, f_adx])
FEATURES["ema+macd"] = make_combo([f_ema_cross, f_macd])
FEATURES["mom5+adx"] = make_combo([f_mom5, f_adx])
FEATURES["rsi+adx"] = make_combo([f_rsi, f_adx])
FEATURES["hh+adx"] = make_combo([f_hh_ll, f_adx])

# windows by idx thirds
sorted_idx = valid_idx
n = len(sorted_idx)
w1 = set(sorted_idx[:n//3])
w2 = set(sorted_idx[n//3:2*n//3])
w3 = set(sorted_idx[2*n//3:])

def eval_feature(name, fn, idx_set):
    tp_long=fp_long=0; tp_short=fp_short=0; n_long=0; n_short=0
    for i in idx_set:
        if i not in labels: continue
        sig = fn(i)
        lab = labels[i]
        if sig == "long":
            n_long += 1
            if lab == "long": tp_long += 1
            else: fp_long += 1
        elif sig == "short":
            n_short += 1
            if lab == "short": tp_short += 1
            else: fp_short += 1
    prec_long = tp_long/n_long if n_long>0 else 0
    prec_short = tp_short/n_short if n_short>0 else 0
    return n_long, prec_long, n_short, prec_short

# base rates
for wname, wset in [("ALL", set(valid_idx)), ("W1", w1), ("W2", w2), ("W3", w3)]:
    nl = sum(1 for i in wset if labels[i]=="long")
    ns = sum(1 for i in wset if labels[i]=="short")
    tot = len(wset)
    print(f"\n=== {wname} (n={tot}) base long={nl/tot:.1%} short={ns/tot:.1%} ===")
    rows = []
    for name, fn in FEATURES.items():
        nlc, plc, nsc, psc = eval_feature(name, fn, wset)
        # combined precision weighted
        total_sig = nl + ns if False else (nlc+nsc)
        if total_sig == 0: 
            continue
        # report min precision across directions that fired, require support
        rows.append((name, nlc, plc, nsc, psc))
    # sort by min(plc,psc) desc but only features with support>=20 in at least one dir
    def key(r):
        nlc, plc, nsc, psc = r[1], r[2], r[3], r[4]
        # min precision among directions with support
        ps = []
        if nlc>=20: ps.append(plc)
        if nsc>=20: ps.append(psc)
        return (sum(ps)/len(ps)) if ps else 0
    rows.sort(key=key, reverse=True)
    print(f"{'feature':14s} {'nL':>5s} {'precL':>6s} {'nS':>5s} {'precS':>6s}")
    for name, nlc, plc, nsc, psc in rows:
        print(f"{name:14s} {nlc:5d} {plc:6.1%} {nsc:5d} {psc:6.1%}")
