"""Measure trend-following entries under one TREND_TSTAT value.

Usage:
    python scratchpad/measure_trend_tstat.py 3.0
    python scratchpad/measure_trend_tstat.py 2.0
"""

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
from app.domain.strategy.modules.utils import _atr_pct, _ema
from app.domain.strategy.regime import RegimeClassifier

value = float(sys.argv[1])
RegimeClassifier.TREND_TSTAT = value

BARS = sorted(json.loads(Path(__file__).with_name("bars.json").read_text()), key=lambda item: int(item[0]))
H = 24
COST_PCT = 0.08


def resample(seconds):
    buckets = {}
    for ts, _o, _h, _l, close, _v in BARS:
        start = (int(ts) // seconds) * seconds
        buckets[start] = float(close)
    starts = sorted(buckets)
    return starts, [buckets[item] for item in starts]


def htf_at(starts, closes, seconds, close_time, cache):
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


def window_of(ts):
    dt = datetime.fromtimestamp(ts, UTC)
    key = (dt.year, dt.month)
    if key >= (2025, 10):
        return "W0"
    if key >= (2024, 9):
        return "W1"
    if key >= (2023, 8):
        return "W2"
    return None


settings = Settings(enabled_strategies="trend-following")
engine = StrategyEngine(settings)
module = engine._strategy_modules["trend-following"]
classifier = engine.regime_classifier
cost_bps = settings.backtest_spread_bps + settings.backtest_slippage_bps
threshold = max(2.0, 0.25 * cost_bps)
cache_4h = {}
cache_1d = {}
starts_4h, closes_4h = resample(4 * 3600)
starts_1d, closes_1d = resample(24 * 3600)

results = {w: {"n": 0, "sum": 0.0} for w in ("W0", "W1", "W2")}
trend_labels = 0
candidates = 0
t0 = time.time()
for entry_bar in range(60, len(BARS) - H):
    sl = BARS[max(0, entry_bar - 559): entry_bar + 1]
    opens = [b[1] for b in sl]
    highs = [b[2] for b in sl]
    lows = [b[3] for b in sl]
    closes = [b[4] for b in sl]
    volumes = [b[5] for b in sl]
    ctx = StrategyContext(
        closes, highs, lows, volumes, "1h", _atr_pct(highs, lows, closes), closes[-1], opens,
        regime_label=None, regime_trend_side=None, htf_trend="none",
    )
    signal = module.evaluate(ctx)
    if signal.action not in {"BUY", "SELL"} or signal.stop_loss is None or signal.take_profit is None:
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
    regime = classifier.classify({"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes})
    if regime.label == "trend":
        trend_labels += 1
    if not engine.is_eligible("trend-following", "1h", regime.label, regime.trend_side):
        continue
    close_time = int(BARS[entry_bar][0]) + 3600
    t4 = htf_at(starts_4h, closes_4h, 4 * 3600, close_time, cache_4h)
    t1 = htf_at(starts_1d, closes_1d, 24 * 3600, close_time, cache_1d)
    htf = t4 if t4 == t1 and t4 != "none" else "none"
    if htf == "down":
        continue
    wname = window_of(int(BARS[entry_bar][0]))
    if wname is None:
        continue
    ret = (float(BARS[entry_bar + H][4]) / float(BARS[entry_bar][4]) - 1.0) * 100.0
    row = results[wname]
    row["n"] += 1
    row["sum"] += ret

print(f"TREND_TSTAT={value} candidates={candidates} trend_labels={trend_labels} elapsed={time.time()-t0:.1f}s")
total_n = 0
total_sum = 0.0
for wname in ("W0", "W1", "W2"):
    row = results[wname]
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