"""Signal-engine accuracy on fresh live MT5 candles. No trades."""

import json
from pathlib import Path

from app.domain.strategy.signal_engine import SignalEngine, signal_candles_from_series

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1.json"
MODEL = ROOT / "artifacts" / "signal_model.pkl"

HORIZON = 5
ATR_THRESHOLD = 0.5


def atr_values(highs, lows, closes, period=14):
    out = {}
    trs = []
    for i in range(len(closes)):
        if i == 0:
            tr = highs[0] - lows[0]
        else:
            tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
        if i >= period - 1:
            out[i] = sum(trs[i - period + 1 : i + 1]) / period
    return out


def main():
    payload = json.loads(DATA.read_text())
    bars = payload["bars"]
    opens = [float(b[1]) for b in bars]
    highs = [float(b[2]) for b in bars]
    lows = [float(b[3]) for b in bars]
    closes = [float(b[4]) for b in bars]
    volumes = [float(b[5]) for b in bars]
    times = [float(b[0]) for b in bars]

    engine = SignalEngine(model_path=str(MODEL))
    atr = atr_values(highs, lows, closes)

    n = len(closes)
    warmup = 60
    usable = n - warmup
    train_end = warmup + int(usable * 0.6)
    val_end = train_end + int(usable * 0.2)
    windows = {
        "train": range(warmup, train_end),
        "validation": range(train_end, val_end),
        "oos": range(val_end, n),
    }

    # Collect a signal direction for each bar once.
    dirs = {}
    for i in range(warmup, n):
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
            continue
        dirs[i] = engine.evaluate(candles).direction

    print(f"Live candles: {len(bars)} bars, model={MODEL.name}")
    print("horizon=5 bars, threshold=0.5 ATR")
    for name, idxs in windows.items():
        total = long_n = short_n = flat_n = accurate = 0
        for i in idxs:
            d = dirs.get(i, "flat")
            total += 1
            if d == "long":
                long_n += 1
            elif d == "short":
                short_n += 1
            else:
                flat_n += 1
            if d in ("long", "short") and i + HORIZON < n and i in atr:
                move = closes[i + HORIZON] - closes[i]
                thr = ATR_THRESHOLD * atr[i]
                if (d == "long" and move >= thr) or (d == "short" and move <= -thr):
                    accurate += 1
        directional = long_n + short_n
        acc = (accurate / directional * 100.0) if directional else 0.0
        print(
            f"{name}: bars={total} long={long_n} short={short_n} flat={flat_n} "
            f"accurate={accurate} accuracy={acc:.1f}%"
        )


if __name__ == "__main__":
    main()
