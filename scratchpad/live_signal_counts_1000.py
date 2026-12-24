"""Count signal-engine directions on the last 1000 live candles."""

import json
from pathlib import Path

from app.domain.strategy.signal_engine import SignalEngine, signal_candles_from_series

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1.json"
MODEL = ROOT / "artifacts" / "signal_model.pkl"

payload = json.loads(DATA.read_text())
bars = payload["bars"][-1000:]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
times = [float(b[0]) for b in bars]

engine = SignalEngine(model_path=str(MODEL))
counts = {"long": 0, "short": 0, "flat": 0, "none": 0}
first_signal = {}
for i in range(len(closes)):
    candles = signal_candles_from_series(
        {
            "opens": opens[: i + 1],
            "highs": highs[: i + 1],
            "lows": lows[: i + 1],
            "closes": closes[: i + 1],
            "volumes": volumes[: i + 1],
            "timestamps": times[: i + 1],
        }
    )
    if candles is None:
        counts["none"] += 1
        continue
    d = engine.evaluate(candles).direction
    counts[d] = counts.get(d, 0) + 1
    if d in ("long", "short") and d not in first_signal:
        first_signal[d] = i

print(f"Last 1000 live bars: {len(bars)}")
print(f"buy (long) = {counts['long']}")
print(f"sell (short) = {counts['short']}")
print(f"flat (no trade) = {counts['flat']}")
print(f"no candle data (warmup) = {counts['none']}")
print("first signal bar index:", first_signal)
