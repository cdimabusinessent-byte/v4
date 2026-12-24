import json
from pathlib import Path
from app.domain.strategy.signal_engine import SignalEngine, SignalCandles

data = json.loads(Path("data/recorded/mt5_h1/EURUSDz.json").read_text())
bars = data["bars"]
times = [b[0] for b in bars]; opens=[b[1] for b in bars]; highs=[b[2] for b in bars]; lows=[b[3] for b in bars]; closes=[b[4] for b in bars]; vols=[b[5] for b in bars]

engine = SignalEngine(engine_key="rsi", min_confidence=0.45)
H=4

def make_signals(thr_rsi_low=30, thr_rsi_high=70):
    sigs=[]
    for i in range(30, len(bars)-H):
        # compute rsi at i
        period=14
        gains=losses=0.0
        for j in range(i-period+1, i+1):
            diff=closes[j]-closes[j-1]
            if diff>0: gains+=diff
            else: losses+=abs(diff)
        avg_gain=gains/period; avg_loss=losses/period
        rsi = 100.0 if avg_loss==0 else 100.0-(100.0/(1.0+avg_gain/avg_loss))
        # signal conditions
        direction=None
        if rsi < thr_rsi_low:
            direction="long"
        elif rsi > thr_rsi_high:
            direction="short"
        if direction is None:
            continue
        fut = closes[i+H]-closes[i]
        correct = (fut>0) if direction=="long" else (fut<0)
        # features
        sma20 = sum(closes[i-19:i+1])/20.0
        sma50 = sum(closes[i-49:i+1])/50.0 if i>=49 else None
        ema_fast = sum(closes[i-8:i+1])/9.0
        ema_slow = sum(closes[i-20:i+1])/21.0
        hour = (times[i]//3600)%24
        vol_spike = vols[i] > (sum(vols[i-9:i+1])/10.0)*1.5
        sigs.append({"i":i,"dir":direction,"rsi":rsi,"correct":correct,"sma20":sma20,"sma50":sma50,"ema_fast":ema_fast,"ema_slow":ema_slow,"hour":hour,"vol_spike":vol_spike,"fut":fut})
    return sigs

base = make_signals()
print("base signals", len(base), "acc", sum(s["correct"] for s in base)/len(base))

def report(name, subset):
    if not subset:
        print(f"{name}: n=0"); return
    print(f"{name}: n={len(subset)} acc={sum(s['correct'] for s in subset)/len(subset):.3f}")

# Only shorts
report("shorts only", [s for s in base if s["dir"]=="short"])
report("longs only", [s for s in base if s["dir"]=="long"])

# Extreme RSI
ext = make_signals(thr_rsi_low=25, thr_rsi_high=75)
report("extreme 25/75", ext)

# EMA aligned (trend-following): long only if ema_fast>ema_slow
aligned = [s for s in base if (s["dir"]=="long" and s["ema_fast"]>s["ema_slow"]) or (s["dir"]=="short" and s["ema_fast"]<s["ema_slow"])]
report("EMA-aligned (trend)", aligned)

# Counter-trend (mean reversion): long only if ema_fast<ema_slow
counter = [s for s in base if (s["dir"]=="long" and s["ema_fast"]<s["ema_slow"]) or (s["dir"]=="short" and s["ema_fast"]>s["ema_slow"])]
report("EMA-counter (meanrev)", counter)

# Volume spike
report("vol spike", [s for s in base if s["vol_spike"]])
report("no vol spike", [s for s in base if not s["vol_spike"]])

# Session hours: London/NY overlap 12-16 UTC
report("overlap 12-16UTC", [s for s in base if 12<=s["hour"]<=16])
report("asian 0-8UTC", [s for s in base if 0<=s["hour"]<=8])

# Short + EMA counter (mean reversion short when price above trend? hmm)
sc = [s for s in base if s["dir"]=="short" and s["ema_fast"]>s["ema_slow"]]
report("short counter-trend (overbought in uptrend)", sc)
sl = [s for s in base if s["dir"]=="long" and s["ema_fast"]<s["ema_slow"]]
report("long counter-trend (oversold in downtrend)", sl)
