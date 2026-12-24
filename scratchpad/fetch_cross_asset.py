"""Fetch 3y H1 cross-asset candles from MT5 for DXY, gold, US indices, oil."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

LOGIN = 486353002
PASSWORD = "$Account07"
SERVER = "Exness-MT5Trial10"
CANDIDATES = ["XAUUSDz", "US500z", "USTECz", "USOILz"]
TOTAL = 30000
CHUNK = 1000

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "recorded"

if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
    print("init failed", mt5.last_error())
    sys.exit(1)

syms = mt5.symbols_get() or []
print("--- possible yield/VIX/bond symbols ---")
for s in syms:
    txt = (s.name + " " + getattr(s, "description", "")).lower()
    if any(k in txt for k in ("yield", "bond", "treas", "note", "vix", "volatility")):
        print(s.name, "|", getattr(s, "description", ""))

for symbol in CANDIDATES:
    if not mt5.symbol_select(symbol, True):
        print(symbol, "symbol_select failed", mt5.last_error())
        continue
    info = mt5.symbol_info(symbol)
    point = float(info.point) if info is not None else 0.0
    all_bars = []
    for start in range(0, TOTAL, CHUNK):
        rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H1, start, CHUNK)
        if rates is None:
            print(symbol, "err at", start, mt5.last_error())
            break
        chunk = [[int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["tick_volume"]), int(r["spread"])] for r in rates]
        all_bars.extend(chunk)
        if len(chunk) < CHUNK:
            break
    by_time = {int(b[0]): b for b in all_bars}
    ordered = [by_time[t] for t in sorted(by_time)]
    out = OUT_DIR / f"{symbol.lower()}_h1_3y.json"
    out.write_text(json.dumps({"symbol": symbol, "timeframe": "1h", "point": point, "bars": ordered}))
    first = datetime.fromtimestamp(ordered[0][0], timezone.utc).isoformat() if ordered else "-"
    last = datetime.fromtimestamp(ordered[-1][0], timezone.utc).isoformat() if ordered else "-"
    print(symbol, "saved", len(ordered), "bars", first, "to", last, "last close", ordered[-1][4] if ordered else "-")
mt5.shutdown()
