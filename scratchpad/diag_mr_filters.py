"""Diagnostic: mean-reversion rejection funnel."""
import json, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens = [float(b[1]) for b in bars]; highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]; closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]

settings = Settings(news_sentiment_bias="-0.6")
engine = StrategyEngine(settings)
engine.apply_governance(["mean-reversion"])

WARMUP = 60
rej = Counter()
sig = 0
for i in range(WARMUP, len(closes)):
    window = {"opens": opens[:i+1], "highs": highs[:i+1], "lows": lows[:i+1], "closes": closes[:i+1], "volumes": volumes[:i+1]}
    atr_pct = _atr_pct(highs[:i+1], lows[:i+1], closes[:i+1])
    price = closes[i]
    rs = engine.regime_classifier.classify(window)
    ctx = StrategyContext(
        closes=closes[:i+1], highs=highs[:i+1], lows=lows[:i+1], volumes=volumes[:i+1],
        timeframe="1h", atr_pct=atr_pct, price=price, opens=opens[:i+1], spread_pct=0.0,
        regime_volatility=rs.volatility, regime_label=rs.label, regime_trend_side=rs.trend_side,
        htf_trend="none", macro_bias=0.0, macro_bias_allowed=True, macro_bias_available=False,
    )
    elig = engine.is_eligible("mean-reversion", "1h", rs.label, rs.trend_side)
    if not elig:
        rej["engine_eligibility"] += 1
        continue
    m = engine._strategy_modules["mean-reversion"]
    s = m.evaluate(ctx)
    if s.action == "HOLD":
        r = s.entry_rule.lower()
        if "not enough" in r: rej["not_enough_bars"] += 1
        elif "zero dispersion" in r: rej["zero_dispersion"] += 1
        elif "trending" in r: rej["adx_trending"] += 1
        elif "inside the" in r: rej["z_threshold"] += 1
        elif "rsi" in r and "confirm" in r: rej["rsi_confirm"] += 1
        else: rej["other"] += 1
    else:
        sig += 1

print("Total bars:", len(closes)-WARMUP)
print("Signals:", sig)
print("Rejections:")
for k,v in rej.most_common():
    print(f"  {k}: {v}")
print("sum:", sum(rej.values())+sig)
