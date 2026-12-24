"""List MT5 symbols that may provide DXY, US yields, gold, and VIX proxies."""

import json
import sys
from pathlib import Path

import MetaTrader5 as mt5

LOGIN = 486353002
PASSWORD = "$Account07"
SERVER = "Exness-MT5Trial10"

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "scratchpad" / "mt5_cross_asset_symbols.json"

if not mt5.initialize(login=LOGIN, password=PASSWORD, server=SERVER):
    print("init failed", mt5.last_error())
    sys.exit(1)

syms = mt5.symbols_get()
print("total symbols:", len(syms) if syms else 0)
rows = []
if syms:
    for s in syms:
        name = s.name
        up = name.upper()
        if any(k in up for k in ("DXY", "USDX", "XAU", "GOLD", "VIX", "US10", "UST", "TNOTE", "BOND", "US30Y", "US5Y", "US2Y", "YIELD", "USOIL", "WTI", "XAG", "SILVER", "US500", "NAS")):
            rows.append({"name": name, "description": getattr(s, "description", ""), "path": getattr(s, "path", "")})
mt5.shutdown()
OUT.write_text(json.dumps(rows, indent=1))
for r in rows:
    print(r["name"], "|", r["description"], "|", r["path"])
