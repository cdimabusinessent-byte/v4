import json
from collections import Counter
from pathlib import Path

from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine

path = Path("data/recorded/eurusdz_1h.json")
payload = json.load(open(path))
bars = payload["bars"]
# build series dict like load_recorded but minimal
# columns: time, open, high, low, close, volume, spread_points
times = [b[0] for b in bars]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
spreads = [float(b[6]) if len(b) > 6 else 0.0 for b in bars]
point = float(payload.get("point", 1e-5))
spread_frac = [s * point / c if c else 0.0 for s, c in zip(spreads, closes)]
# attach spread to closes? We'll pass spread_pct per bar.
data = {"timestamps": times, "opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes}

strategies = ["breakout", "momentum", "smart-money-concepts", "mean-reversion", "grid", "trend-following", "pivot-breakout"]

# Use last N bars
N = 500
start_idx = len(closes) - N
WARM = 60
abs_start = start_idx + WARM

for name in strategies:
    settings = Settings(enabled_strategies=name, strategy_candle_mode="1h")
    engine = PaperStrategyEngine(settings, strategy_parameters={})
    engine._active_strategy_names = [name]
    actions = Counter()
    reasons = Counter()
    regimes = Counter()
    n_eval = 0
    for index in range(abs_start, len(closes)):
        window = {k: v[:index+1] for k, v in data.items()}
        bar_spread = spread_frac[index-1]
        dec = engine.evaluate(window, "1h", spread_pct=bar_spread, cost_bps=8.0)
        actions[dec.action] += 1
        regimes[dec.regime] += 1
        if dec.block_reason:
            reasons[dec.block_reason[:70]] += 1
        n_eval += 1
    rate = (actions["BUY"]+actions["SELL"]) / max(1, n_eval)
    print(f"{name:28s} evals={n_eval:4d} BUY={actions['BUY']:4d} SELL={actions['SELL']:4d} HOLD={actions['HOLD']:4d} rate={rate:.1%}", flush=True)
    if reasons:
        for r, c in reasons.most_common(2):
            print(f"      {c:4d} {r}")
