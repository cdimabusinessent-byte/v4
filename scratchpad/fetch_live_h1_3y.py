"""Fetch 3 years of live MT5 EURUSDz H1 candles."""

import json
import sys
from pathlib import Path

import MetaTrader5 as mt5

LOGIN = 486353002
PASSWORD = "$Account07"
SERVER = "Exness-MT5Trial10"
SYMBOL = "EURUSDz"
TOTAL = 30000  # About 3.4 years of H1 bars; stops when history ends.
CHUNK = 1000

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "recorded" / "eurusdz_live_h1_3y.json"


def main() -> None:
    if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
        print("init failed", mt5.last_error())
        sys.exit(1)
    mt5.symbol_select(SYMBOL, True)
    info = mt5.symbol_info(SYMBOL)
    point = float(info.point) if info is not None else 1e-5

    all_bars: list[list[float]] = []
    for start in range(0, TOTAL, CHUNK):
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
        all_bars.extend(chunk)
        print("start", start, "got", len(chunk), "total", len(all_bars), flush=True)
        if len(chunk) < CHUNK:
            break
    mt5.shutdown()

    # Remove duplicates by time, then sort oldest to newest.
    by_time = {int(bar[0]): bar for bar in all_bars}
    ordered = [by_time[t] for t in sorted(by_time)]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"symbol": SYMBOL, "timeframe": "1h", "point": point, "bars": ordered})
    )
    print("FINAL", len(ordered), "unique bars, saved to", OUT)
    if ordered:
        from datetime import datetime, timezone

        first = datetime.fromtimestamp(int(ordered[0][0]), timezone.utc)
        last = datetime.fromtimestamp(int(ordered[-1][0]), timezone.utc)
        print("first", first.isoformat(), "last", last.isoformat())
        print("last close", ordered[-1][4], "spread>0 bars", sum(1 for b in ordered if b[6] > 0))


if __name__ == "__main__":
    main()
