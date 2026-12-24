import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.signal_engine import SignalEngine, signal_candles_from_series

payload = json.loads((ROOT / "data/recorded/eurusdz_live_h1_3y.json").read_text())
bars = payload["bars"]
opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]; lows=[float(b[3]) for b in bars]
closes=[float(b[4]) for b in bars]; volumes=[float(b[5]) for b in bars]; times=[float(b[0]) for b in bars]
engine = SignalEngine(model_path=str(ROOT / "artifacts/signal_model.pkl"))
print("loaded:", engine.is_loaded, "min_confidence:", engine.min_confidence)
for i in [209, 15000, len(closes) - 1]:
    candles = signal_candles_from_series({
        "opens": opens[:i+1], "highs": highs[:i+1], "lows": lows[:i+1],
        "closes": closes[:i+1], "volumes": volumes[:i+1], "timestamps": times[:i+1],
    })
    r = engine.evaluate(candles)
    print(i, r.direction, r.confidence, r.reason)
