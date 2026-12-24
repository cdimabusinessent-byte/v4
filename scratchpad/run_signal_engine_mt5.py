from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import MetaTrader5 as mt5

import os
from app.config import get_settings
from app.domain.strategy.signal_engine import SignalCandles, SignalEngine, load_signal_scorer

out_dir = Path("scratchpad")
out_dir.mkdir(exist_ok=True)
settings = get_settings()
model_path = os.environ.get("SIGNAL_MODEL_PATH", settings.signal_model_path)
model_tag = Path(model_path).stem
scorer = load_signal_scorer(model_path)
engine = SignalEngine(scorer=scorer, min_confidence=getattr(settings, "signal_min_confidence", 0.55))
print("model:", model_path)

if not mt5.initialize():
    raise SystemExit(f"MT5 init failed: {mt5.last_error()}")

symbols = [s.name for s in mt5.symbols_get() if s.visible or s.select]
# Prefer FX-like pairs; keep all selectable
selected = []
for name in symbols:
    info = mt5.symbol_info(name)
    if info is None:
        continue
    if not info.visible:
        mt5.symbol_select(name, True)
    selected.append(name)

print(f"Total symbols: {len(selected)}")

results = []
# incremental save path
csv_path = out_dir / f"mt5_signal_engine_results_{model_tag}.csv"
json_path = out_dir / f"mt5_signal_engine_results_{model_tag}.json"
# resume: load already processed symbols
already = set()
if not csv_path.exists():
    with csv_path.open("w", newline="") as f:
        csv.DictWriter(f, fieldnames=["symbol", "status", "bars", "direction", "confidence", "reason", "error"]).writeheader()
if csv_path.exists():
    try:
        with csv_path.open() as f:
            for row in csv.DictReader(f):
                already.add(row["symbol"])
                results.append(row)
    except Exception:
        pass
for i, sym in enumerate(selected, 1):
    if sym in already:
        continue
    mt5.symbol_select(sym, True)
    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_H1, 0, 250)
    if rates is None or len(rates) < 60:
        r = {"symbol": sym, "status": "no_data", "bars": 0 if rates is None else len(rates)}
        results.append(r)
        try:
            with csv_path.open("a", newline="") as f:
                csv.DictWriter(f, fieldnames=["symbol", "status", "bars", "direction", "confidence", "reason", "error"]).writerow({k: r.get(k, "") for k in ["symbol", "status", "bars", "direction", "confidence", "reason", "error"]})
        except Exception:
            pass
        continue
    opens = [float(r["open"]) for r in rates]
    highs = [float(r["high"]) for r in rates]
    lows = [float(r["low"]) for r in rates]
    closes = [float(r["close"]) for r in rates]
    volumes = [float(r["tick_volume"]) for r in rates]
    times = [int(r["time"]) for r in rates]
    candles = SignalCandles(opens=opens, highs=highs, lows=lows, closes=closes, volumes=volumes, times=times)
    try:
        res = engine.evaluate(candles, symbol=sym)
        results.append({
            "symbol": sym,
            "status": "ok",
            "bars": len(rates),
            "direction": res.direction,
            "confidence": round(float(res.confidence), 4),
            "reason": res.reason,
        })
    except Exception as exc:
        results.append({"symbol": sym, "status": "error", "bars": len(rates), "error": str(exc)})
    r = results[-1]
    # incremental flush
    try:
        with csv_path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["symbol", "status", "bars", "direction", "confidence", "reason", "error"])
            w.writerow({k: r.get(k, "") for k in w.fieldnames})
    except Exception as e:
        print("flush err", repr(e), flush=True)
    if i % 20 == 0:
        print(f"Processed {i}/{len(selected)}", flush=True)

mt5.shutdown()

json_path = out_dir / f"mt5_signal_engine_results_{model_tag}.json"
csv_path = out_dir / f"mt5_signal_engine_results_{model_tag}.csv"
json_path.write_text(json.dumps(results, indent=2))

# Summary
from collections import Counter
dirs = Counter(r.get("direction", r.get("status")) for r in results)
print("Summary directions:", dict(dirs))
print(f"Saved {len(results)} results to {json_path} and {csv_path}")
