import json, sys
import MetaTrader5 as mt5
from pathlib import Path

LOGIN=486353002
PASSWORD="$Account07"
SERVER="Exness-MT5Trial10"
SYMBOL="EURUSDz"
TOTAL=21000
CHUNK=1000

ok = mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER)
print("init", ok, mt5.last_error())
if not ok:
    sys.exit(1)
mt5.symbol_select(SYMBOL, True)

starts = sorted(range(0, TOTAL, CHUNK), reverse=True)
all_bars = []
for sp in starts:
    if len(all_bars) >= TOTAL:
        break
    rates = mt5.copy_rates_from_pos(SYMBOL, mt5.TIMEFRAME_H1, sp, CHUNK)
    if rates is None:
        print("err at", sp, mt5.last_error()); break
    chunk = [[int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["tick_volume"])] for r in rates]
    all_bars = chunk + all_bars
    print("sp", sp, "got", len(chunk), "total", len(all_bars))
    if len(chunk) < CHUNK:
        break

mt5.shutdown()
all_bars = all_bars[-TOTAL:]
Path("bars.json").write_text(json.dumps(all_bars))
print("FINAL", len(all_bars))