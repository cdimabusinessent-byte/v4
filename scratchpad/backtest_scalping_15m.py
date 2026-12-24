import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_15m.json"
payload = json.loads(DATA.read_text())
bars = (payload["bars"] if "bars" in payload else payload["data"])[:2000]
# detect bar format
print("keys:", list(payload.keys())[:5])
print("first bar:", bars[0])
opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]
volumes=[float(b[5]) for b in bars]
data={"opens":opens,"highs":highs,"lows":lows,"closes":closes,"volumes":volumes}
settings=Settings(news_sentiment_bias="-0.6")
engine=StrategyEngine(settings)
engine.apply_governance(["scalping"])
mod=engine._strategy_modules["scalping"]
WARMUP=60; COST=8e-4
st={"open":None,"trades":[]}
for i in range(WARMUP,len(closes)):
    atr_pct=_atr_pct(highs[:i+1],lows[:i+1],closes[:i+1])
    price=closes[i]
    regime=engine.regime_classifier.classify({k:v[:i+1] for k,v in data.items()})
    eligible=engine.is_eligible("scalping","15m",regime.label,regime.trend_side)
    action="HOLD"; sig=None
    if eligible:
        ctx=StrategyContext(closes=closes[:i+1],highs=highs[:i+1],lows=lows[:i+1],volumes=volumes[:i+1],
            timeframe="15m",atr_pct=atr_pct,price=price,opens=opens[:i+1],spread_pct=0.0,
            regime_volatility=regime.volatility,regime_label=regime.label,regime_trend_side=regime.trend_side,
            htf_trend="none",macro_bias=0.0,macro_bias_allowed=True,macro_bias_available=False)
        sig=mod.evaluate(ctx); action=sig.action
    if st["open"] is not None:
        ei,ep,sl,tp=st["open"]
        hit_sl=sl is not None and lows[i]<=sl
        hit_tp=tp is not None and highs[i]>=tp
        if hit_sl or hit_tp:
            exit_px=sl if (hit_sl and not hit_tp) or (hit_sl and hit_tp) else tp
            if exit_px is None: exit_px=price
            net=(exit_px-ep)/ep-COST
            st["trades"].append(net); st["open"]=None
    if st["open"] is None and action=="BUY":
        st["open"]=(i,price,sig.stop_loss,sig.take_profit)
    elif st["open"] is not None and action=="SELL":
        ei,ep,sl,tp=st["open"]
        net=(price-ep)/ep-COST
        st["trades"].append(net); st["open"]=None
if st["open"] is not None:
    ei,ep,sl,tp=st["open"]; price=closes[-1]
    net=(price-ep)/ep-COST
    st["trades"].append(net); st["open"]=None
tr=st["trades"]; n=len(tr); wins=[x for x in tr if x>0]
print("scalping 15m:", n, "trades", "wr", round(len(wins)/n,3) if n else 0, "exp", round(sum(tr)/n,4) if n else 0)
# save
import json as _j
_j.dump({"trades":n,"wr":(len(wins)/n if n else 0),"exp":(sum(tr)/n if n else 0)}, open(ROOT/"scratchpad"/"scalping_5m.json","w"))
