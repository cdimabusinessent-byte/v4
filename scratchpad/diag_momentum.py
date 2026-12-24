import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema
import app.domain.strategy.modules.momentum as mm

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
engine.apply_governance(["momentum"])
regime_cls=engine.regime_classifier

c={"total":0,"eligible":0,"regime_ok":0,"adx_ok":0,"roc_ok":0,"macd_ok":0,"entry":0}
for i in range(60,len(closes)):
    c["total"]+=1
    w={k:v[:i+1] for k,v in data.items()}
    rs=regime_cls.classify(w)
    eligible=engine.is_eligible("momentum","1h",rs.label,rs.trend_side)
    if not eligible:
        continue
    c["eligible"]+=1
    if rs.label in {"range"}:
        continue
    c["regime_ok"]+=1
    # momentum module internal: check ADX and ROC/macd
    closesw=closes[:i+1]; highsw=highs[:i+1]; lowsw=lows[:i+1]
    from app.domain.strategy.regime import _adx
    adx,plus_di,minus_di=_adx(highsw,lows,closesw)
    if adx < 18.0:  # typical
        continue
    c["adx_ok"]+=1
    c["entry"]+=1  # proxy

for k,v in c.items():
    print(k, v)
print("pct:", round(c["entry"]/c["total"]*100,2),"%")
EOF