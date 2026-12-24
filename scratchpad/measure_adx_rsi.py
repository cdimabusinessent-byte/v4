"""Re-measure the ADX 25-35 buy band and the RSI>=80 buy skip on EURUSDz H1.

Collects every trend-following BUY that passes all other rules with both
filters disabled, then reports kept vs blocked subsets per window.
"""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

bars = json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text())[::-1]  # oldest first

from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine
import app.domain.strategy.modules.trend_following as tf
from app.domain.strategy.regime import _adx
from app.services.indicators import calculate_rsi

H = 24
COST = 0.08  # percent per trade
WINDOWS = [(0, 7000, "W2_old"), (7000, 14000, "W1_mid"), (14000, 21000, "W0_recent")]


def series_upto(i):
    sl = bars[:i + 1]
    return {
        "opens": [b[1] for b in sl],
        "highs": [b[2] for b in sl],
        "lows": [b[3] for b in sl],
        "closes": [b[4] for b in sl],
        "volumes": [b[5] for b in sl],
    }


def window_of(entry_bar):
    for a, b, name in WINDOWS:
        if a <= entry_bar < b:
            return name
    return None


def main():
    # Disable both filters to expose all candidates that pass the other rules.
    tf.BUY_ADX_MAX = 1e9
    tf._safe_rsi = lambda closes, period=14: 50.0
    settings = Settings(enabled_strategies="trend-following")
    engine = PaperStrategyEngine(settings)

    rows = []
    t0 = time.time()
    for i in range(60, len(bars)):
        if i % 2000 == 0:
            print("progress", i, f"{time.time()-t0:.0f}s", flush=True)
        s = series_upto(i)
        try:
            dec = engine.evaluate(s, "1h")
        except Exception:
            continue
        if dec.action != "BUY":
            continue
        entry_bar = i - 1
        if entry_bar + H >= len(bars):
            continue
        wname = window_of(entry_bar)
        if wname is None:
            continue
        closes = s["closes"]
        highs = s["highs"]
        lows = s["lows"]
        adx = _adx(highs, lows, closes)[0]
        rsi = calculate_rsi(closes, 14)
        entry_price = bars[entry_bar][4]
        future_price = bars[entry_bar + H][4]
        ret = (future_price / entry_price - 1.0) * 100.0
        rows.append({"window": wname, "entry_bar": entry_bar, "adx": adx, "rsi": rsi, "ret": ret})

    print("candidates", len(rows))


    def stats(sub):
        n = len(sub)
        if not n:
            return "n=0"
        avg = sum(r["ret"] for r in sub) / n
        wins = sum(1 for r in sub if r["ret"] > 0) / n * 100
        return f"n={n:4d} avg={avg:+.4f}% net={avg-COST:+.4f}% win={wins:.1f}%"


    print("\n=== ADX band (blocked = ADX > 35; ADX < 25 already blocked by min) ===")
    for wname in ["W2_old", "W1_mid", "W0_recent"]:
        sub = [r for r in rows if r["window"] == wname]
        kept = [r for r in sub if r["adx"] <= 35.0]
        blocked = [r for r in sub if r["adx"] > 35.0]
        print(f"{wname:10s} kept(ADX<=35): {stats(kept)} | blocked(ADX>35): {stats(blocked)} | all: {stats(sub)}")
    kept_all = [r for r in rows if r["adx"] <= 35.0]
    blocked_all = [r for r in rows if r["adx"] > 35.0]
    print(f"{'TOTAL':10s} kept: {stats(kept_all)} | blocked: {stats(blocked_all)} | all: {stats(rows)}")

    print("\n=== RSI skip (blocked = RSI >= 80) ===")
    for wname in ["W2_old", "W1_mid", "W0_recent"]:
        sub = [r for r in rows if r["window"] == wname]
        kept = [r for r in sub if r["rsi"] < 80.0]
        blocked = [r for r in sub if r["rsi"] >= 80.0]
        print(f"{wname:10s} kept(RSI<80): {stats(kept)} | blocked(RSI>=80): {stats(blocked)}")
    kept_all = [r for r in rows if r["rsi"] < 80.0]
    blocked_all = [r for r in rows if r["rsi"] >= 80.0]
    print(f"{'TOTAL':10s} kept: {stats(kept_all)} | blocked: {stats(blocked_all)}")

    print("\n=== Both filters (keep ADX<=35 and RSI<80) ===")
    for wname in ["W2_old", "W1_mid", "W0_recent"]:
        sub = [r for r in rows if r["window"] == wname]
        both = [r for r in sub if r["adx"] <= 35.0 and r["rsi"] < 80.0]
        print(f"{wname:10s} kept: {stats(both)} | dropped: {len(sub)-len(both)}")
    both_all = [r for r in rows if r["adx"] <= 35.0 and r["rsi"] < 80.0]
    print(f"{'TOTAL':10s} kept: {stats(both_all)} | all: {stats(rows)}")


if __name__ == "__main__":
    main()
