"""Regenerate tests/golden/signal_golden.json.

Run from the repository root, only when a decision change is intended:

    .venv/bin/python tools/gen_golden.py

The output must be committed together with the change, and the commit must say why
the previous decisions were wrong. See ``STRATEGY_TUNING_GUIDE.md`` step 6.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine


def make_series(seed: int, n: int = 240, drift: float = 0.0, wave: float = 0.0, vol: float = 0.0005):
    closes = []
    price = 100.0
    for i in range(n):
        move = drift + (wave * math.sin(i / 7.0)) + (vol * math.sin(i / 2.3))
        price = price * (1.0 + move)
        closes.append(round(price, 6))
    highs = [round(c * (1.0 + 0.0008 + vol * 0.5), 6) for c in closes]
    lows = [round(c * (1.0 - 0.0008 - vol * 0.5), 6) for c in closes]
    volumes = [round(100.0 + 40.0 * (1.0 + math.sin((i + seed) / 3.0)), 6) for i in range(n)]
    return {"closes": closes, "highs": highs, "lows": lows, "volumes": volumes}


CASES = {
    "flat": make_series(0, drift=0.0, wave=0.0),
    "up-trend": make_series(1, drift=0.0008, wave=0.0),
    "down-trend": make_series(2, drift=-0.0008, wave=0.0),
    "high-vol": make_series(3, drift=0.0, wave=0.004, vol=0.003),
    "low-vol": make_series(4, drift=0.0, wave=0.0, vol=0.00005),
}

ENGINES = {
    "default": None,
    "trend-momentum": "trend-following,momentum",
    "pivot-mean": "pivot-breakout,mean-reversion",
}

golden: dict = {"engines": {}}
for engine_name, enabled in ENGINES.items():
    settings = Settings() if enabled is None else Settings(enabled_strategies=enabled)
    engine = StrategyEngine(settings)
    payload = {"enabled_strategies": enabled, "active": engine.active_strategy_names, "cases": {}}
    for case_name, series in CASES.items():
        payload["cases"][case_name] = {}
        for timeframe in ("15m", "1h", "1d"):
            decision = engine.evaluate(series, timeframe)
            payload["cases"][case_name][timeframe] = {
                "action": decision.action,
                "confidence": decision.confidence,
                "stop_loss": decision.stop_loss,
                "take_profit": decision.take_profit,
                "regime": decision.regime,
                "strategies": [[s.name, s.action, s.confidence] for s in decision.all_strategies],
            }
    golden["engines"][engine_name] = payload

out = REPO / "tests" / "golden" / "signal_golden.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(golden, indent=2, sort_keys=True) + "\n")
print("wrote", out, out.stat().st_size, "bytes")
print("engines:", list(golden["engines"]))
