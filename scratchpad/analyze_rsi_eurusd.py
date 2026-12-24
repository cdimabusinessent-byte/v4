import json, math
from pathlib import Path
from app.domain.strategy.signal_engine import SignalEngine, SignalCandles

data = json.loads(Path("data/recorded/mt5_h1/EURUSDz.json").read_text())
bars = data["bars"]
print("total bars", len(bars))
# bars: [ts, open, high, low, close, vol]
times = [b[0] for b in bars]
opens = [b[1] for b in bars]
highs = [b[2] for b in bars]
lows = [b[3] for b in bars]
closes = [b[4] for b in bars]
vols = [b[5] for b in bars]

engine = SignalEngine(engine_key="rsi", min_confidence=0.45)

# For each bar, signal at bar i uses bars up to i (causal). Accuracy: next 4-bar direction.
H = 4
signals = []  # list of dicts
for i in range(20, len(bars)-H):
    sc = SignalCandles(
        opens=opens[:i+1], highs=highs[:i+1], lows=lows[:i+1],
        closes=closes[:i+1], volumes=vols[:i+1], times=times[:i+1],
    )
    res = engine.evaluate(sc, symbol="EURUSDz")
    if res.direction in ("long","short"):
        # future return over H bars
        fut = closes[i+H] - closes[i]
        # accuracy: long -> price up; short -> price down
        if res.direction == "long":
            correct = fut > 0
        else:
            correct = fut < 0
        signals.append({"i":i, "ts":times[i], "dir":res.direction, "conf":res.confidence, "rsi_reason":res.reason, "fut":fut, "correct":correct})

print("total signals:", len(signals))
longs = [s for s in signals if s["dir"]=="long"]
shorts = [s for s in signals if s["dir"]=="short"]
print("longs", len(longs), "accuracy", sum(s["correct"] for s in longs)/len(longs) if longs else 0)
print("shorts", len(shorts), "accuracy", sum(s["correct"] for s in shorts)/len(shorts) if shorts else 0)
print("overall accuracy", sum(s["correct"] for s in signals)/len(signals) if signals else 0)

# High confidence subset
for thr in (0.45, 0.6, 0.7, 0.8):
    sub = [s for s in signals if s["conf"]>=thr]
    if sub:
        acc = sum(s["correct"] for s in sub)/len(sub)
        print(f"conf>={thr}: n={len(sub)} acc={acc:.3f}")

# Try filter: only signals aligned with 20-bar trend (close vs SMA20)
filtered = []
for s in signals:
    i = s["i"]
    sma20 = sum(closes[i-19:i+1])/20.0
    trend_up = closes[i] > sma20
    # aligned: long & trend_up, short & not trend_up
    aligned = (s["dir"]=="long" and trend_up) or (s["dir"]=="short" and not trend_up)
    if aligned:
        filtered.append(s)
print("trend-aligned signals:", len(filtered), "acc:", sum(s["correct"] for s in filtered)/len(filtered) if filtered else 0)

# Save summary
Path("scratchpad/rsi_eurusd_summary.json").write_text(json.dumps({
    "total_bars": len(bars),
    "signals": len(signals),
    "longs": len(longs),
    "long_acc": (sum(s["correct"] for s in longs)/len(longs) if longs else 0),
    "shorts": len(shorts),
    "short_acc": (sum(s["correct"] for s in shorts)/len(shorts) if shorts else 0),
    "overall_acc": (sum(s["correct"] for s in signals)/len(signals) if signals else 0),
    "trend_aligned_n": len(filtered),
    "trend_aligned_acc": (sum(s["correct"] for s in filtered)/len(filtered) if filtered else 0),
}, indent=2))
print("saved")
