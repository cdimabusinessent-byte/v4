"""Sweep one RegimeClassifier knob on the recorded 1m trend windows.

Usage:
    python scratchpad/tune_regime.py TREND_TSTAT 3.0 2.5 2.0 1.5
    python scratchpad/tune_regime.py TREND_ADX 25 20 18

Only the named knob changes; all others stay at their defaults. The script
also checks flat and random-walk series for stray entries.
"""

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.regime import RegimeClassifier
from tools.strategy_bench import REAL_WINDOW, WARM_UP, load_recorded, real_windows

TF = "1m"
path = ROOT / "data" / "recorded" / f"eurusdz_{TF}.json"
payload, data, spreads = load_recorded(path)
bars = payload["bars"]
flats, ups, downs = real_windows(data)
windows = [("up", s) for s in ups] + [("down", s) for s in downs]

knob = sys.argv[1]
values = [float(v) for v in sys.argv[2:]]


def count_entries(series, tf):
    engine = StrategyEngine(Settings())
    total = 0
    for i in range(60, len(series["closes"])):
        prefix = {k: v[: i + 1] for k, v in series.items()}
        decision = engine.evaluate(prefix, tf)
        if decision.action in {"BUY", "SELL"}:
            total += 1
    return total


def flat_series(n=240):
    return {"opens": [1.0] * n, "highs": [1.0] * n, "lows": [1.0] * n, "closes": [1.0] * n, "volumes": [1.0] * n}


def random_walk_series(n=240, seed=1):
    rng = random.Random(seed)
    closes = [1.0]
    for _ in range(n - 1):
        closes.append(closes[-1] * (1 + rng.gauss(0, 0.001)))
    highs = [c * 1.0005 for c in closes]
    lows = [c * 0.9995 for c in closes]
    opens = [closes[0]] + closes[:-1]
    return {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": [1.0] * n}


for value in values:
    setattr(RegimeClassifier, knob, value)
    engine = StrategyEngine(Settings())
    trend_labels = 0
    total_evals = 0
    entries = 0
    eligible_distribution = {}
    for kind, start in windows:
        window = {k: v[start:start + REAL_WINDOW] for k, v in data.items()}
        window_spreads = spreads[start:start + REAL_WINDOW]
        for index in range(WARM_UP, REAL_WINDOW):
            prefix = {k: v[: index + 1] for k, v in window.items()}
            closed = {k: v[: index] for k, v in window.items()}
            state = engine.regime_classifier.classify(closed)
            if state.label == "trend":
                trend_labels += 1
            eligible = [name for name in engine.active_strategy_names if engine.is_eligible(name, TF, state.label, state.trend_side)]
            eligible_distribution[len(eligible)] = eligible_distribution.get(len(eligible), 0) + 1
            decision = engine.evaluate(prefix, TF, spread_pct=window_spreads[index - 1])
            total_evals += 1
            if decision.action in {"BUY", "SELL"}:
                entries += 1
    print(
        f"{knob}={value}: trend_labels={trend_labels}/{total_evals}, "
        f"entries={entries}, eligible={eligible_distribution}, "
        f"flat_entries={count_entries(flat_series(), TF)}, "
        f"rw_entries={count_entries(random_walk_series(), TF)}"
    )