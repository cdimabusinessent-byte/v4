"""Diagnostic: count trend-following rejections per filter over 6 months."""
import json, sys
from collections import Counter, defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
WARMUP = 60

payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]

settings = Settings(news_sentiment_bias="-0.6")
engine = StrategyEngine(settings)
engine.apply_governance(["trend-following"])

# categorise a HOLD reason into a filter bucket
def bucket(reason):
    r = reason.lower()
    if "choppy" in r or "regime" in r and "trend side" in r:
        return "regime_eligibility"
    if "high volatility" in r:
        return "high_volatility"
    if "drift" in r:
        return "drift_500"
    if "higher-timeframe" in r or "higher timeframe" in r:
        return "htf_trend"
    if "down-trend" in r or "sell side disabled" in r:
        return "sell_disabled"
    if "adx" in r and "outside buy band" in r:
        return "adx_band"
    if "no established trend" in r:
        return "adx_min_or_ema"
    if "higher highs" in r or "swing structure" in r or "structure" in r:
        return "market_structure"
    if "pullback depth" in r:
        return "pullback_depth"
    if "turn-back" in r or "reclaim" in r or "turn" in r:
        return "ema_reclaim_turn"
    if "eligible" in r or "not eligible" in r:
        return "engine_eligibility"
    return "other_hold"

eligible_count = 0
mod_calls = 0
rej = Counter()
signals = 0
for i in range(WARMUP, len(closes)):
    window = {"opens": opens[:i+1], "highs": highs[:i+1], "lows": lows[:i+1], "closes": closes[:i+1], "volumes": volumes[:i+1]}
    atr_pct = _atr_pct(highs[:i+1], lows[:i+1], closes[:i+1])
    price = closes[i]
    rs = engine.regime_classifier.classify(window)
    regime, trend_side, vol = rs.label, rs.trend_side, rs.volatility
    ctx = StrategyContext(
        closes=closes[:i+1], highs=highs[:i+1], lows=lows[:i+1],
        volumes=volumes[:i+1], timeframe="1h", atr_pct=atr_pct, price=price,
        opens=opens[:i+1], spread_pct=0.0,
        regime_volatility=vol, regime_label=regime, regime_trend_side=trend_side,
        htf_trend="none", macro_bias=0.0, macro_bias_allowed=True, macro_bias_available=False,
    )
    elig = engine.is_eligible("trend-following", "1h", regime, trend_side)
    if not elig:
        rej["engine_eligibility"] += 1
        continue
    eligible_count += 1
    mod = engine._strategy_modules["trend-following"]
    sig = mod.evaluate(ctx)
    if sig.action == "HOLD":
        rej[bucket(sig.entry_rule)] += 1
    else:
        signals += 1

print("Total bars (after warmup):", len(closes)-WARMUP)
print("Engine-eligible bars:", eligible_count)
print("Entry signals (BUY):", signals)
print()
print("Rejection counts by filter:")
for k, v in rej.most_common():
    print(f"  {k}: {v}")
print()
print("Sum rejections + signals:", sum(rej.values()) + signals, "(should equal eligible bars)")
