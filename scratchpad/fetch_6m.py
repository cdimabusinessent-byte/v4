import json, sys
import MetaTrader5 as mt5
from pathlib import Path

LOGIN=486353002
PASSWORD="$Account07"
SERVER="Exness-MT5Trial10"
SYMBOL="EURUSDz"
TOTAL=4500
CHUNK=1000

ok = mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER)
print("init", ok, mt5.last_error())
if not ok:
    sys.exit(1)
mt5.symbol_select(SYMBOL, True)
info = mt5.symbol_info(SYMBOL)
point = float(info.point) if info is not None else 1e-5
print("point", point)

starts = sorted(range(0, TOTAL, CHUNK), reverse=True)
all_bars = []
for sp in starts:
    if len(all_bars) >= TOTAL:
        break
    rates = mt5.copy_rates_from_pos(SYMBOL, mt5.TIMEFRAME_H1, sp, CHUNK)
    if rates is None:
        print("err at", sp, mt5.last_error()); break
    chunk = [[int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["tick_volume"]), int(r["spread"])] for r in rates]
    all_bars = chunk + all_bars
    print("sp", sp, "got", len(chunk), "total", len(all_bars))
    if len(chunk) < CHUNK:
        break

mt5.shutdown()
all_bars = all_bars[-TOTAL:]
out = Path("data/recorded/eurusdz_6m_h1.json")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps({"symbol": SYMBOL, "timeframe": "1h", "point": point, "bars": all_bars}))
print("FINAL", len(all_bars), "saved to", out)
