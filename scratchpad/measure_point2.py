"""Re-run the Point 2 measurement method on the sorted EURUSDz H1 bars.

Faithful to the 2026-12-17 script (sorted bars, 560-bar trailing window,
120-bucket HTF EMA windows, EV gate, month-based windows), with the regime
classifier evaluated only for candidate bars.
"""
from __future__ import annotations

import bisect
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema, _safe_rsi

BARS = sorted(json.loads(Path(__file__).with_name("bars.json").read_text()), key=lambda item: int(item[0]))
H = 24
COST_PCT = 0.08


def resample(seconds: int) -> tuple[list[int], list[float]]:
    buckets: dict[int, float] = {}
    for ts, _o, _h, _l, close, _v in BARS:
        start = (int(ts) // seconds) * seconds
        buckets[start] = float(close)
    starts = sorted(buckets)
    return starts, [buckets[item] for item in starts]


STARTS_4H, CLOSES_4H = resample(4 * 3600)
STARTS_1D, CLOSES_1D = resample(24 * 3600)


def htf_at(starts: list[int], closes: list[float], seconds: int, close_time: int, cache: dict[int, str]) -> str:
    last_index = bisect.bisect_right(starts, close_time - seconds) - 1
    if last_index < 0:
        return "none"
    if last_index in cache:
        return cache[last_index]
    window = closes[max(0, last_index - 119): last_index + 1]
    if len(window) < 50:
        result = "none"
    else:
        fast = _ema(window, 20)
        slow = _ema(window, 50)
        result = "up" if fast > slow else "down" if fast < slow else "none"
    cache[last_index] = result
    return result


def window_of(ts: int) -> str | None:
    dt = datetime.fromtimestamp(ts, UTC)
    key = (dt.year, dt.month)
    if key >= (2025, 10):
        return "W0"
    if key >= (2024, 9):
        return "W1"
    if key >= (2023, 8):
        return "W2"
    return None


VARIANTS = {
    "baseline": {"htf": False, "skip_bal": False, "skip_none": False, "strict": False},
    "htf_neutral": {"htf": True, "skip_bal": False, "skip_none": False, "strict": False},
    "htf_neutral_skip_bal": {"htf": True, "skip_bal": True, "skip_none": True, "strict": False},
    "htf_neutral_keep_bal": {"htf": True, "skip_bal": False, "skip_none": True, "strict": False},
    "htf_strict_skip_bal": {"htf": True, "skip_bal": True, "skip_none": True, "strict": True},
    "htf_strict_keep_bal": {"htf": True, "skip_bal": False, "skip_none": True, "strict": True},
}

results = {name: {w: {"n": 0, "sum": 0.0} for w in ("W0", "W1", "W2")} for name in VARIANTS}
counts = {name: {"balanced": 0, "non_balanced": 0} for name in VARIANTS}

settings = Settings(enabled_strategies="trend-following")
engine = StrategyEngine(settings)
module = engine._strategy_modules["trend-following"]
classifier = engine.regime_classifier
cost_bps = settings.backtest_spread_bps + settings.backtest_slippage_bps
threshold = max(2.0, 0.25 * cost_bps)
cache_4h: dict[int, str] = {}
cache_1d: dict[int, str] = {}

t0 = time.time()
candidates = 0
for entry_bar in range(60, len(BARS) - H):
    sl = BARS[max(0, entry_bar - 559): entry_bar + 1]
    opens = [b[1] for b in sl]
    highs = [b[2] for b in sl]
    lows = [b[3] for b in sl]
    closes = [b[4] for b in sl]
    volumes = [b[5] for b in sl]
    # Module signal does not depend on the regime fields in this method.
    ctx = StrategyContext(
        closes,
        highs,
        lows,
        volumes,
        "1h",
        _atr_pct(highs, lows, closes),
        closes[-1],
        opens,
        regime_label=None,
        regime_trend_side=None,
        htf_trend="none",
    )
    signal = module.evaluate(ctx)
    if signal.action not in {"BUY", "SELL"} or signal.stop_loss is None or signal.take_profit is None:
        continue
    if "--legacy-rsi" in sys.argv and signal.action == "BUY" and _safe_rsi(closes, 14) >= 80.0:
        continue
    price = closes[-1]
    risk = abs(price - signal.stop_loss)
    reward = abs(signal.take_profit - price)
    if risk <= 0 or reward / risk < 2.0:
        continue
    p_hit = signal.confidence
    sl_bps = risk / price * 10000.0
    tp_bps = reward / price * 10000.0
    ev_bps = p_hit * tp_bps - (1.0 - p_hit) * sl_bps - cost_bps
    if ev_bps < threshold:
        continue
    candidates += 1
    regime = classifier.classify(
        {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes}
    )
    if not engine.is_eligible("trend-following", "1h", regime.label, regime.trend_side):
        continue
    close_time = int(BARS[entry_bar][0]) + 3600
    t4 = htf_at(STARTS_4H, CLOSES_4H, 4 * 3600, close_time, cache_4h)
    t1 = htf_at(STARTS_1D, CLOSES_1D, 24 * 3600, close_time, cache_1d)
    htf = t4 if t4 == t1 and t4 != "none" else "none"
    wname = window_of(int(BARS[entry_bar][0]))
    if wname is None:
        continue
    ret = (float(BARS[entry_bar + H][4]) / float(BARS[entry_bar][4]) - 1.0) * 100.0
    for name, cfg in VARIANTS.items():
        if cfg["skip_bal"] and regime.label == "balanced":
            continue
        if cfg["skip_none"] and regime.trend_side == "none":
            continue
        if cfg["htf"]:
            if cfg["strict"]:
                if htf != ("up" if signal.action == "BUY" else "down"):
                    continue
            else:
                if (signal.action == "BUY" and htf == "down") or (signal.action == "SELL" and htf == "up"):
                    continue
        row = results[name][wname]
        row["n"] += 1
        row["sum"] += ret
        counts[name]["balanced" if regime.label == "balanced" else "non_balanced"] += 1

print(f"sorted bars={BARS[0][0]}..{BARS[-1][0]} candidates={candidates} elapsed={time.time()-t0:.1f}s")
for name in VARIANTS:
    print(f"\n{name}  balanced={counts[name]['balanced']} non_balanced={counts[name]['non_balanced']}")
    total_n = 0
    total_sum = 0.0
    for wname in ("W0", "W1", "W2"):
        row = results[name][wname]
        n = row["n"]
        if n:
            avg = row["sum"] / n
            net = avg - COST_PCT
            total_n += n
            total_sum += row["sum"]
            print(f"  {wname}: n={n} avg={avg:+.4f}% net={net:+.4f}%")
        else:
            print(f"  {wname}: n=0")
    if total_n:
        print(f"  Total: n={total_n} net={total_sum/total_n - COST_PCT:+.4f}%")
