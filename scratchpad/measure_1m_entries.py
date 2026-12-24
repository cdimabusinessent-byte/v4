"""Measure 1m entries and 24-bar returns under one TREND_TSTAT value.

Usage:
    python scratchpad/measure_1m_entries.py 2.0
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.regime import RegimeClassifier
from tools.strategy_bench import REAL_WINDOW, WARM_UP, load_recorded, real_windows

TF = "1m"
value = float(sys.argv[1])
RegimeClassifier.TREND_TSTAT = value

path = ROOT / "data" / "recorded" / f"eurusdz_{TF}.json"
payload, data, spreads = load_recorded(path)
bars = payload["bars"]
flats, ups, downs = real_windows(data)
windows = [("up", s) for s in ups] + [("down", s) for s in downs]

engine = StrategyEngine(Settings())
entries = []
trend_labels = 0
total = 0
for kind, start in windows:
    window = {k: v[start:start + REAL_WINDOW] for k, v in data.items()}
    window_spreads = spreads[start:start + REAL_WINDOW]
    for index in range(WARM_UP, REAL_WINDOW):
        prefix = {k: v[: index + 1] for k, v in window.items()}
        closed = {k: v[: index] for k, v in window.items()}
        state = engine.regime_classifier.classify(closed)
        if state.label == "trend":
            trend_labels += 1
        decision = engine.evaluate(prefix, TF, spread_pct=window_spreads[index - 1])
        total += 1
        if decision.action in {"BUY", "SELL"}:
            entry_price = float(bars[start + index][4])
            exit_price = float(bars[start + index + 24][4]) if start + index + 24 < len(bars) else None
            if exit_price is not None:
                ret = (exit_price / entry_price - 1.0) * 100.0
                net = ret - 0.08
                entries.append((kind, start + index, decision.action, net))

print(f"TREND_TSTAT={value}: trend_labels={trend_labels}/{total}, entries={len(entries)}")
if entries:
    nets = [e[3] for e in entries]
    wins = sum(1 for n in nets if n > 0)
    print(f"  avg net={sum(nets)/len(nets):+.4f}%, win_rate={100*wins/len(nets):.1f}%, n={len(nets)}")
    for e in entries:
        print(f"  {e[0]} bar={e[1]} {e[2]} net={e[3]:+.4f}%")