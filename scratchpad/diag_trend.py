import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scratchpad"))
from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema
from app.domain.strategy.regime import _adx
import app.domain.strategy.modules.trend_following as tf

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]
volumes=[float(b[5]) for b in bars]
data={"opens":opens,"highs":highs,"lows":lows,"closes":closes,"volumes":volumes}
settings=Settings(news_sentiment_bias="-0.6")
engine=StrategyEngine(settings)
engine.apply_governance(["trend-following"])
regime_cls=engine.regime_classifier

# Counters
c={"total":0,"eligible":0,"regime_ok":0,"not_highvol":0,"drift_ok":0,"side_up":0,"adx_ok":0,"depth_ok":0,"entry":0}
for i in range(60,len(closes)):
    c["total"]+=1
    w={k:v[:i+1] for k,v in data.items()}
    rs=regime_cls.classify(w)
    eligible=engine.is_eligible("trend-following","1h",rs.label,rs.trend_side)
    if not eligible:
        continue
    c["eligible"]+=1
    # regime gate
    if rs.label in {"range","transitional"} or rs.trend_side=="none":
        continue
    c["regime_ok"]+=1
    if rs.volatility=="high":
        continue
    c["not_highvol"]+=1
    # drift
    if len(closes[:i+1])>500:
        base=closes[:i+1][-501]
        drift=(closes[i]/base)-1.0
        if abs(drift)>=0.02:
            continue
    c["drift_ok"]+=1
    # side
    closesw=closes[:i+1]; highsw=highs[:i+1]; lowsw=lows[:i+1]
    ema_fast=_ema(closesw,20); ema_slow=_ema(closesw,50)
    adx,plus_di,minus_di=__import__("app.domain.strategy.regime",fromlist=["_adx"])._adx(highsw,lows,closesw)
    side="none"
    if ema_fast>ema_slow and plus_di>minus_di:
        side="up"
    elif ema_fast<ema_slow and minus_di>plus_di:
        side="down"
    if side!="up":
        continue
    c["side_up"]+=1
    if adx<tf.BUY_ADX_MIN or adx>tf.BUY_ADX_MAX:
        continue
    c["adx_ok"]+=1
    # depth
    atr_pct=_atr_pct(highsw,lows,closesw)
    price=closes[i]
    atr_abs=max(atr_pct*price,price*1e-9)
    extreme=max(highsw[-10:]) if side=="up" else min(lows[-10:])
    depth=(extreme-price)/atr_abs if side=="up" else (price-extreme)/atr_abs
    if depth<tf.BUY_DEPTH_MIN or depth>tf.BUY_DEPTH_MAX:
        continue
    c["depth_ok"]+=1
    c["entry"]+=1

for k,v in c.items():
    print(k, v)
print("pct of total:", round(c["entry"]/c["total"]*100,2),"%")
