"""Broader scan of the engine on recorded EURUSDz bars, split by regime."""

import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine

FILES = (
    ("1d", 3),
    ("4h", 15),
    ("1h", 30),
    ("15m", 15),
    ("5m", 15),
    ("1m", 15),
)

engine = StrategyEngine(Settings())

for tf, stride in FILES:
    path = ROOT / "data" / "recorded" / f"eurusdz_{tf}.json"
    payload = json.loads(path.read_text())
    point = float(payload["point"])
    bars = payload["bars"]
    data = {
        "opens": [float(b[1]) for b in bars],
        "highs": [float(b[2]) for b in bars],
        "lows": [float(b[3]) for b in bars],
        "closes": [float(b[4]) for b in bars],
        "volumes": [float(b[5]) for b in bars],
    }
    spreads = [float(b[6]) * point / float(b[4]) if float(b[4]) > 0 else 0.0 for b in bars]
    actions = Counter()
    by_regime = defaultdict(Counter)
    total = 0
    for index in range(60, len(bars), stride):
        window = {key: values[: index + 1] for key, values in data.items()}
        decision = engine.evaluate(window, tf, spread_pct=spreads[index - 1])
        actions[decision.action] += 1
        by_regime[decision.regime][decision.action] += 1
        total += 1
    first = datetime.fromtimestamp(int(bars[0][0]), timezone.utc).strftime("%Y-%m-%d")
    last = datetime.fromtimestamp(int(bars[-1][0]), timezone.utc).strftime("%Y-%m-%d")
    print(f"\n### {tf} ({len(bars)} bars, {first}..{last}, stride {stride}, {total} evals)")
    print("actions:", dict(actions), "entry rate: %.2f%%" % (100.0 * (actions["BUY"] + actions["SELL"]) / total))
    for regime, counts in sorted(by_regime.items()):
        n = sum(counts.values())
        entries = counts["BUY"] + counts["SELL"]
        print(f"  {regime:15s} eval {n:4d}  BUY {counts['BUY']:3d}  SELL {counts['SELL']:3d}  rate {100.0 * entries / n:5.2f}%")
    sys.stdout.flush()
