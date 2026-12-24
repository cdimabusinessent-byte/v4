import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine

bars = json.loads(Path("bars.json").read_text())
# bars: list of [time, open, high, low, close, vol]
def series_upto(i):
    sl = bars[:i+1]
    return {
        "opens": [b[1] for b in sl],
        "highs": [b[2] for b in sl],
        "lows": [b[3] for b in sl],
        "closes": [b[4] for b in sl],
        "volumes": [b[5] for b in sl],
    }

settings = Settings(enabled_strategies="trend-following")
engine = PaperStrategyEngine(settings)

H = 24
windows = [(0,7000,"W0 recent"),(7000,14000,"W1 2024-09..2025-10"),(14000,21000,"W2 2023-08..2024-09")]

results = {name: {"n":0,"wins":0,"sum":0.0,"rets":[]} for _,_,name in windows}

for i in range(60, len(bars)):
    if i % 500 == 0:
        print('progress', i, flush=True)
    s = series_upto(i)
    try:
        dec = engine.evaluate(s, "1h")
    except Exception as e:
        print("err", e); continue
    if dec.action != "BUY":
        continue
    entry_bar = i - 1
    if entry_bar + H >= len(bars):
        continue
    # window by entry_bar
    wname = None
    for (a,b,name) in windows:
        if a <= entry_bar < b:
            wname = name; break
    if wname is None:
        continue
    entry_price = bars[entry_bar][4]
    future_price = bars[entry_bar+H][4]
    ret = (future_price/entry_price - 1.0)*100.0
    results[wname]["n"] += 1
    results[wname]["sum"] += ret
    if ret > 0:
        results[wname]["wins"] += 1
    results[wname]["rets"].append(ret)

for (a,b,name) in windows:
    r = results[name]
    n = r["n"]
    avg = r["sum"]/n if n else 0.0
    win = r["wins"]/n*100 if n else 0.0
    net = avg - 0.08
    print(f"{name}: n={n} win={win:.1f}% avg={avg:+.4f}% net={net:+.4f}%")