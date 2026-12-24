import json
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "recorded"
SYMBOLS = ["EURUSDz", "GBPUSDz"]
BARS = 10000


def main() -> None:
    assert mt5.initialize(), mt5.last_error()
    OUT.mkdir(parents=True, exist_ok=True)
    for symbol in SYMBOLS:
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H1, 0, BARS)
        assert rates is not None and len(rates) > 0, (symbol, mt5.last_error())
        rows = []
        for rate in rates:
            rows.append(
                [
                    int(rate["time"]),
                    float(rate["open"]),
                    float(rate["high"]),
                    float(rate["low"]),
                    float(rate["close"]),
                    float(rate["tick_volume"]),
                    int(rate["spread"]),
                ]
            )
        rows.sort(key=lambda item: item[0])
        payload = {
            "symbol": symbol,
            "timeframe": "H1",
            "bars": len(rows),
            "start": datetime.fromtimestamp(rows[0][0], tz=timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(rows[-1][0], tz=timezone.utc).isoformat(),
            "columns": ["time", "open", "high", "low", "close", "volume", "spread_points"],
            "bars_data": rows,
        }
        # Keep the same key name as the other recorded files.
        payload["bars"] = rows
        del payload["bars_data"]
        path = OUT / f"{symbol.lower()}_1h.json"
        path.write_text(json.dumps(payload))
        print(symbol, len(rows), payload["start"], payload["end"], "spread points median", sorted(r[6] for r in rows)[len(rows) // 2])
    mt5.shutdown()


if __name__ == "__main__":
    main()
