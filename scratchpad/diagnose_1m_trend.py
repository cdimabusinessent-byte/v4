"""Count which gate refuses the 1m trend-window setups on recorded EURUSDz bars.

Replays the exact windows picked by tools/strategy_bench.py real_series() for
the 1m file. No thresholds are changed.
"""

import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.utils import _weight_by_regime
from tools.strategy_bench import REAL_WINDOW, WARM_UP, load_recorded, real_windows, run, trend_tstat

TF = "1m"
path = ROOT / "data" / "recorded" / f"eurusdz_{TF}.json"
payload, data, spreads = load_recorded(path)
bars = payload["bars"]

flats, ups, downs = real_windows(data)
windows = [("up", start) for start in ups] + [("down", start) for start in downs]

engine = StrategyEngine(Settings())
threshold = engine.DIRECTIONAL_AGREEMENT_THRESHOLD
gate_counts = Counter()
quorum_detail = Counter()
eligible_counts = Counter()
regime_counts = Counter()
regime_side_counts = Counter()
module_counts = defaultdict(Counter)
module_reasons = defaultdict(Counter)
ev_values = []

print("Windows replayed (160 bars, 60 warm-up, 100 evaluations each):")
for kind, start in windows:
    tstat = trend_tstat(data["closes"][start:start + REAL_WINDOW])
    first = datetime.fromtimestamp(int(bars[start][0]), timezone.utc).strftime("%Y-%m-%d %H:%M")
    last = datetime.fromtimestamp(int(bars[start + REAL_WINDOW - 1][0]), timezone.utc).strftime("%Y-%m-%d %H:%M")
    print(f"- {kind}: start {start}, {first}..{last} UTC, window t-stat {tstat:+.2f}")

def reason_bucket(text: str) -> str:
    text = re.sub(r"-?\d+\.\d+", "N", text)
    text = re.sub(r"-?\d+", "N", text)
    return text.split(";")[0].split(":")[0][:90]

total = 0
for kind, start in windows:
    window = {key: values[start:start + REAL_WINDOW] for key, values in data.items()}
    window_spreads = spreads[start:start + REAL_WINDOW]
    for index in range(WARM_UP, REAL_WINDOW):
        prefix = {key: values[: index + 1] for key, values in window.items()}
        decision = engine.evaluate(prefix, TF, spread_pct=window_spreads[index - 1])
        total += 1

        closed = {key: values[: index] for key, values in window.items()}
        state = engine.regime_classifier.classify(closed)
        regime_counts[state.label] += 1
        regime_side_counts[(state.label, state.trend_side)] += 1

        eligible = [
            name
            for name in engine.active_strategy_names
            if engine.is_eligible(name, TF, state.label, state.trend_side)
        ]
        eligible_counts[len(eligible)] += 1

        signals = {signal.name: signal for signal in decision.all_strategies}
        for name in eligible:
            signal = signals.get(name)
            if signal is None:
                module_counts[name]["missing"] += 1
                continue
            module_counts[name][signal.action] += 1
            if signal.action == "HOLD":
                module_reasons[name][reason_bucket(signal.entry_rule)] += 1

        directional = [signal for signal in decision.all_strategies if signal.action in {"BUY", "SELL"}]
        if decision.action in {"BUY", "SELL"}:
            gate_counts["entry"] += 1
            continue
        reason = decision.block_reason or ""
        if reason.startswith("Contributors"):
            gate_counts["independence"] += 1
        elif reason.startswith("EV "):
            gate_counts["EV gate"] += 1
            ev_values.append(decision.ev_bps)
        elif reason.startswith("Reward-to-risk"):
            gate_counts["2R gate"] += 1
        elif reason:
            gate_counts["other block"] += 1
        elif not eligible:
            gate_counts["no eligible strategy (regime filter)"] += 1
        elif len(directional) == 0:
            gate_counts["quorum (0 directional votes)"] += 1
        elif len(directional) == 1:
            gate_counts["quorum (1 directional vote)"] += 1
        else:
            weighted = _weight_by_regime(decision.all_strategies, decision.regime)
            total_weight = sum(abs(value) for value in weighted)
            agreement = sum(weighted) / total_weight if total_weight else 0.0
            if abs(agreement) < threshold:
                gate_counts["agreement threshold"] += 1
            else:
                gate_counts["other hold"] += 1

print(f"\nTotal evaluations: {total}")

print("\nRegime labels:")
for label, count in sorted(regime_counts.items(), key=lambda item: -item[1]):
    print(f"- {label}: {count}")

print("\nRegime + trend side:")
for (label, side), count in sorted(regime_side_counts.items(), key=lambda item: -item[1]):
    print(f"- {label} / {side}: {count}")

print("\nEligible strategies per bar:")
for count, bars_n in sorted(eligible_counts.items()):
    print(f"- {count} eligible: {bars_n} bars")

print("\nFirst refusing gate / outcome:")
for gate, count in sorted(gate_counts.items(), key=lambda item: -item[1]):
    print(f"- {gate}: {count}")
if ev_values:
    print(f"- EV blocked values: {ev_values}")

print("\nModule filters (only bars where the module is eligible):")
for name in sorted(module_counts):
    counts = module_counts[name]
    print(f"- {name}: BUY {counts['BUY']}, SELL {counts['SELL']}, HOLD {counts['HOLD']}, total {sum(counts.values())}")
    for reason, count in sorted(module_reasons[name].items(), key=lambda item: -item[1])[:6]:
        print(f"    {count:4d}  {reason}")
