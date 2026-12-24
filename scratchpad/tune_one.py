import json, sys, time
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
opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]
volumes=[float(b[5]) for b in bars]
data={"opens":opens,"highs":highs,"lows":lows,"closes":closes,"volumes":volumes}

def prepare(end):
    settings=Settings(news_sentiment_bias="-0.6")
    engine=StrategyEngine(settings)
    regimes=[]; atrs=[]
    for i in range(60,end):
        w={k:v[:i+1] for k,v in data.items()}
        rs=engine.regime_classifier.classify(w)
        regimes.append((rs.label,rs.trend_side,rs.volatility))
        atrs.append(_atr_pct(highs[:i+1],lows[:i+1],closes[:i+1]))
    return engine,regimes,atrs

def run_one(name, params=None, start=60, end=None):
    if end is None: end=len(closes)
    engine,regimes,atrs=prepare(end)
    if params:
        engine.apply_strategy_parameters({name: params})
    engine.apply_governance([name])
    mod=engine._strategy_modules[name]
    st={"open":None,"trades":[]}
    for idx,i in enumerate(range(start,end)):
        if idx < start-60: 
            continue
        # map: regimes list index = i-60
        ri=i-60
        if ri < 0 or ri >= len(regimes): 
            continue
        regime_label,trend_side,vol=regimes[ri]
        atr_pct=atrs[ri]
        price=closes[i]
        eligible=engine.is_eligible(name,"1h",regime_label,trend_side)
        action="HOLD"; sig=None
        if eligible:
            ctx=StrategyContext(closes=closes[:i+1],highs=highs[:i+1],lows=lows[:i+1],volumes=volumes[:i+1],
                timeframe="1h",atr_pct=atr_pct,price=price,opens=opens[:i+1],spread_pct=0.0,
                regime_volatility=vol,regime_label=regime_label,regime_trend_side=trend_side,
                htf_trend="none",macro_bias=0.0,macro_bias_allowed=True,macro_bias_available=False)
            sig=mod.evaluate(ctx)
            action=sig.action
        if st["open"] is not None:
            ei,ep,sl,tp=st["open"]
            hit_sl = sl is not None and lows[i]<=sl
            hit_tp = tp is not None and highs[i]>=tp
            if hit_sl or hit_tp:
                exit_px = sl if (hit_sl and not hit_tp) or (hit_sl and hit_tp) else tp
                if exit_px is None: exit_px=price
                net=(exit_px-ep)/ep - 8e-4
                st["trades"].append(net)
                st["open"]=None
        if st["open"] is None and action=="BUY":
            st["open"]=(i,price,sig.stop_loss,sig.take_profit)
        elif st["open"] is not None and action=="SELL":
            ei,ep,sl,tp=st["open"]
            net=(price-ep)/ep - 8e-4
            st["trades"].append(net)
            st["open"]=None
    if st["open"] is not None:
        ei,ep,sl,tp=st["open"]
        price=closes[end-1]
        net=(price-ep)/ep - 8e-4
        st["trades"].append(net)
        st["open"]=None
    tr=st["trades"]
    n=len(tr)
    wins=[x for x in tr if x>0]
    wr=len(wins)/n if n else 0.0
    exp=sum(tr)/n if n else 0.0
    return n,wr,exp

t=time.time()
n,wr,exp=run_one("trend-following", end=2250)
print("trend-following train:", n, round(wr,3), round(exp,4), "time", round(time.time()-t,1))
