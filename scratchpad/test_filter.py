import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine

bars = json.loads(Path("bars.json").read_text())
def series_upto(i):
    sl = bars[:i+1]
    return {"opens":[b[1] for b in sl],"highs":[b[2] for b in sl],"lows":[b[3] for b in sl],"closes":[b[4] for b in sl],"volumes":[b[5] for b in sl]}

settings = Settings(enabled_strategies="trend-following")
engine = PaperStrategyEngine(settings)

cnt=0
for i in range(60, 2000):
    s=series_upto(i)
    dec=engine.evaluate(s,"1h")
    if dec.action=="BUY":
        cnt+=1
print("BUY count 60-2000:", cnt, file=sys.stderr)