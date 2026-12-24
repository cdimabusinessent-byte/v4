"""Stage 1: build long/short/flat trend labels for each bar.

A bar is 'long' when price moves up at least THRESHOLD ATR over the next
HORIZON bars. It is 'short' when it moves down at least THRESHOLD ATR. Else
'flat' (noise). Labels are saved to scratchpad/labels.json.
"""
import json, math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
OUT = ROOT / "scratchpad" / "labels.json"

HORIZON = 5
THRESHOLD_ATR = 0.5
WARMUP = 60


def atr(highs, lows, closes, period=14):
    trs = []
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i],
                abs(highs[i] - closes[i-1]),
                abs(lows[i] - closes[i-1]))
        trs.append(tr)
    if len(trs) < period:
        return None
    # simple SMA of last period TRs
    return sum(trs[-period:]) / period


payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
times = [b[0] for b in bars]

labels = []
for i in range(WARMUP, len(closes) - HORIZON):
    a = atr(highs[:i+1], lows[:i+1], closes[:i+1])
    if a is None or a <= 0:
        continue
    fwd = closes[i + HORIZON] - closes[i]
    fwd_atr = fwd / a
    if fwd_atr >= THRESHOLD_ATR:
        lab = "long"
    elif fwd_atr <= -THRESHOLD_ATR:
        lab = "short"
    else:
        lab = "flat"
    labels.append({
        "idx": i,
        "time": times[i],
        "close": closes[i],
        "atr": a,
        "fwd_atr": round(fwd_atr, 3),
        "label": lab,
    })

from collections import Counter
print("Total labelled bars:", len(labels))
print(Counter(l["label"] for l in labels))
OUT.write_text(json.dumps({"horizon": HORIZON, "threshold_atr": THRESHOLD_ATR,
                          "warmup": WARMUP, "labels": labels}, indent=2))
print("Saved", OUT)
