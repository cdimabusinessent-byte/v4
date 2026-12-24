import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS
from app.domain.strategy.signal_engine import SignalCandles, SignalEngine

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_9000.json"
MODEL_V2 = ROOT / "artifacts" / "signal_model_v2.pkl"
HORIZON = 5
ATR_THRESHOLD = 0.5


def load_data():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    times = [float(b[0]) for b in bars]
    opens = [float(b[1]) for b in bars]
    highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]
    closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    return times, opens, highs, lows, closes, volumes


def atr_series(highs, lows, closes, period=14):
    n = len(closes)
    tr = [0.0] * n
    tr[0] = highs[0] - lows[0]
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    out = [0.0] * n
    out[period - 1] = sum(tr[:period]) / period
    for i in range(period, n):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def make_candles(times, opens, highs, lows, closes, volumes, end):
    start = max(0, end - 299)
    sl = slice(start, end + 1)
    return SignalCandles(
        opens=[float(x) for x in opens[sl]],
        highs=[float(x) for x in highs[sl]],
        lows=[float(x) for x in lows[sl]],
        closes=[float(x) for x in closes[sl]],
        volumes=[float(x) for x in volumes[sl]],
        times=[float(x) for x in times[sl]],
    )


def run(name, engine, times, opens, highs, lows, closes, volumes, atr):
    n = len(closes)
    counts = {"long": 0, "short": 0, "flat": 0}
    hits = 0
    scored = 0
    total_iters = n - MIN_BARS - HORIZON + 1
    for idx, i in enumerate(range(MIN_BARS - 1, n - HORIZON)):
        candles = make_candles(times, opens, highs, lows, closes, volumes, i)
        result = engine.evaluate(candles, symbol="EURUSDz")
        if idx % 1000 == 0:
            print(f"{name} progress {idx}/{total_iters}", flush=True)
        d = result.direction
        counts[d] += 1
        if d in ("long", "short") and i + HORIZON < n and atr[i] > 0:
            scored += 1
            fwd = closes[i + HORIZON] - closes[i]
            thr = ATR_THRESHOLD * atr[i]
            ok = (d == "long" and fwd >= thr) or (d == "short" and fwd <= -thr)
            if ok:
                hits += 1
    total = counts["long"] + counts["short"] + counts["flat"]
    acc = 100.0 * hits / scored if scored else 0.0
    signal_rate = 100.0 * (counts["long"] + counts["short"]) / total if total else 0.0
    return counts, scored, hits, acc, signal_rate


def main():
    times, opens, highs, lows, closes, volumes = load_data()
    atr = atr_series(highs, lows, closes)
    engines = {
        "v2": SignalEngine(model_path=MODEL_V2, engine_key="v2"),
        "rsi": SignalEngine(engine_key="rsi"),
        "ema": SignalEngine(engine_key="ema"),
    }
    for name, engine in engines.items():
        counts, scored, hits, acc, signal_rate = run(name, engine, times, opens, highs, lows, closes, volumes, atr)
        print(
            f"{name:4s} long={counts['long']:5d} short={counts['short']:5d} flat={counts['flat']:5d} "
            f"signal_rate={signal_rate:5.1f}% scored={scored:5d} hits={hits:5d} accuracy={acc:5.1f}%"
        )


if __name__ == "__main__":
    main()
