from __future__ import annotations
import json
from pathlib import Path
import MetaTrader5 as mt5

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "recorded" / "mt5_h1"

# Reuse collect script's classifier by importing it.
import sys
sys.path.insert(0, str(ROOT / "scratchpad"))
from collect_mt5_h1 import asset_class

mt5.initialize()
changed = 0
counts = {}
for f in sorted(DATA_DIR.glob("*.json")):
    payload = json.loads(f.read_text())
    name = payload["symbol"]
    info = mt5.symbol_info(name)
    if info is None:
        continue
    new_ac = asset_class(info)
    old_ac = payload.get("asset_class")
    counts[new_ac] = counts.get(new_ac, 0) + 1
    if new_ac != old_ac:
        payload["asset_class"] = new_ac
        f.write_text(json.dumps(payload))
        changed += 1
mt5.shutdown()
print("patched files:", changed)
print("new counts:", counts)
