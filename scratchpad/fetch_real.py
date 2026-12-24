"""Record real EURUSDz bars (mid/bid OHLC + recorded spread) from MT5.

Writes data/recorded/eurusdz_<tf>.json. The bar spread field is in points;
ask = bid + spread * point. The Exness trial terminal records zero spread on
most bars, so zero is kept as recorded (not replaced).
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "recorded"
SYMBOL = "EURUSDz"

TIMEFRAMES = (
    ("1d", mt5.TIMEFRAME_D1, 10000),
    ("4h", mt5.TIMEFRAME_H4, 10000),
    ("1h", mt5.TIMEFRAME_H1, 21000),
    ("15m", mt5.TIMEFRAME_M15, 10000),
    ("5m", mt5.TIMEFRAME_M5, 10000),
    ("1m", mt5.TIMEFRAME_M1, 10000),
)


def main() -> None:
    if not mt5.initialize():
        print("init failed", mt5.last_error())
        sys.exit(1)
    mt5.symbol_select(SYMBOL, True)
    info = mt5.symbol_info(SYMBOL)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, tf, limit in TIMEFRAMES:
        rates = mt5.copy_rates_from_pos(SYMBOL, tf, 0, limit)
        if rates is None:
            print(name, "failed", mt5.last_error())
            continue
        bars = [
            [
                int(row["time"]),
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
                float(row["tick_volume"]),
                int(row["spread"]),
            ]
            for row in rates
        ]
        bars.sort(key=lambda item: item[0])
        payload = {
            "symbol": SYMBOL,
            "timeframe": name,
            "source": "MT5 Exness-MT5Trial10 copy_rates_from_pos",
            "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "point": float(info.point),
            "quote_spread_points": int(info.spread),
            "columns": ["time", "open", "high", "low", "close", "volume", "spread_points"],
            "bars": bars,
        }
        path = OUT / f"eurusdz_{name}.json"
        path.write_text(json.dumps(payload, separators=(",", ":")))
        nonzero = sum(1 for bar in bars if bar[6] > 0)
        print(name, len(bars), "bars,", nonzero, "with spread > 0,", path.name, path.stat().st_size // 1024, "KB")
    mt5.shutdown()


if __name__ == "__main__":
    main()
