"""Fetch fresh live H1 candles from MT5 and save them for verification."""

import json
import sys
from pathlib import Path

import MetaTrader5 as mt5

LOGIN = 486353002
PASSWORD = "$Account07"
SERVER = "Exness-MT5Trial10"
SYMBOL = "EURUSDz"
TOTAL = 2000
CHUNK = 1000

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "recorded" / "eurusdz_live_h1.json"


def main() -> None:
    if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
        print("init failed", mt5.last_error())
        sys.exit(1)
    mt5.symbol_select(SYMBOL, True)
    info = mt5.symbol_info(SYMBOL)
    point = float(info.point) if info is not None else 1e-5

    all_bars: list[list[float]] = []
    for start in sorted(range(0, TOTAL, CHUNK), reverse=True):
        rates = mt5.copy_rates_from_pos(SYMBOL, mt5.TIMEFRAME_H1, start, CHUNK)
        if rates is None:
            print("err at", start, mt5.last_error())
            break
        chunk = [
            [
                int(r["time"]),
                float(r["open"]),
                float(r["high"]),
                float(r["low"]),
                float(r["close"]),
                float(r["tick_volume"]),
                int(r["spread"]),
            ]
            for r in rates
        ]
        all_bars = chunk + all_bars
        if len(chunk) < CHUNK:
            break
    mt5.shutdown()

    all_bars.sort(key=lambda item: item[0])
    all_bars = all_bars[-TOTAL:]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"symbol": SYMBOL, "timeframe": "1h", "point": point, "bars": all_bars})
    )
    print("FINAL", len(all_bars), "bars, saved to", OUT)
    if all_bars:
        print("first", all_bars[0][0], "last", all_bars[-1][0], "last close", all_bars[-1][4])


if __name__ == "__main__":
    main()
