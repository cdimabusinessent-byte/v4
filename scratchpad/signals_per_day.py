import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain.strategy.feature_engineering import FEATURE_NAMES, MIN_BARS
from app.domain.strategy.signal_engine import SignalCandles, SignalEngine

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_9000.json"
MODEL_V2 = ROOT / "artifacts" / "signal_model_v2.pkl"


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


def main():
    times, opens, highs, lows, closes, volumes = load_data()
    engine = SignalEngine(model_path=MODEL_V2, engine_key="v2")
    n = len(closes)
    per_day = {}  # date -> {long, short, flat}
    for i in range(MIN_BARS - 1, n):
        candles = make_candles(times, opens, highs, lows, closes, volumes, i)
        result = engine.evaluate(candles, symbol="EURUSDz")
        d = result.direction
        day = datetime.fromtimestamp(times[i], tz=timezone.utc).date().isoformat()
        per_day.setdefault(day, {"long": 0, "short": 0, "flat": 0})
        per_day[day][d] += 1
        if (i - (MIN_BARS - 1)) % 500 == 0:
            print(f"progress {i}/{n}", flush=True)

    print("date       long short flat signals total")
    for day in sorted(per_day):
        c = per_day[day]
        sig = c["long"] + c["short"]
        total = c["long"] + c["short"] + c["flat"]
        print(f"{day}  {c['long']:4d} {c['short']:4d} {c['flat']:4d} {sig:7d} {total:5d}")

    # summary stats
    sigs = [per_day[d]["long"] + per_day[d]["short"] for d in per_day]
    print()
    print(f"days={len(per_day)}")
    print(f"total signals={sum(sigs)}")
    print(f"avg signals/day={sum(sigs)/len(sigs):.2f}")
    print(f"min={min(sigs)} max={max(sigs)}")
    # distribution
    from collections import Counter
    print("distribution (signals/day -> days):", dict(sorted(Counter(sigs).items())))


if __name__ == "__main__":
    main()
