import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.domain.strategy.feature_engineering import FEATURE_NAMES, compute_feature_matrix
from app.domain.strategy.signal_engine import MIN_CONFIDENCE, load_signal_scorer

payload = json.loads((ROOT / "data/recorded/eurusdz_live_h1_3y.json").read_text())
bars = payload["bars"]
times=[float(b[0]) for b in bars]; opens=[float(b[1]) for b in bars]
highs=[float(b[2]) for b in bars]; lows=[float(b[3]) for b in bars]
closes=[float(b[4]) for b in bars]; volumes=[float(b[5]) for b in bars]
i = 25000
full = compute_feature_matrix(opens, highs, lows, closes, volumes, times)
pref = compute_feature_matrix(opens[:i+1], highs[:i+1], lows[:i+1], closes[:i+1], volumes[:i+1], times[:i+1])
f1 = full[i]; f2 = pref[i]
diffs = [(FEATURE_NAMES[k], f1[k], f2[k]) for k in range(len(f1)) if f1[k] != f2[k]]
print("feature diffs:", len(diffs), diffs[:10])
scorer = load_signal_scorer(ROOT / "artifacts/signal_model.pkl")
p1 = scorer(dict(zip(FEATURE_NAMES, f1)))
p2 = scorer(dict(zip(FEATURE_NAMES, f2)))
print("scores bulk:", p1, "prefix:", p2)
print("conf bulk:", max(p1["long"], p1["short"]), "prefix:", max(p2["long"], p2["short"]), "threshold:", MIN_CONFIDENCE)
