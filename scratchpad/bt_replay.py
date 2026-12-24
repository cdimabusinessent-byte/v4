import json, random
from pathlib import Path
from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.signal_engine import SignalEngine, signal_candles_from_series

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"

def replay(use_signal_engine):
    payload = json.loads(DATA.read_text())
    bars = payload["bars"][-300:]
    opens=[float(b[1]) for b in bars]; highs=[float(b[2]) for b in bars]
    lows=[float(b[3]) for b in bars]; closes=[float(b[4]) for b in bars]
    volumes=[float(b[5]) for b in bars]; times=[float(b[0]) for b in bars]
    settings = Settings(news_sentiment_bias="-0.6", strategy_min_confidence_threshold=0.5)
    engine = StrategyEngine(settings)
    engine.apply_governance([c["name"] for c in engine.strategy_catalog()])
    sig_engine = SignalEngine(model_path=str(ROOT/"artifacts"/"signal_model.pkl")) if use_signal_engine else None

    cash=1000.0; open_qty=0.0; entry_cost=0.0; stop=0.0; tp=0.0
    completed=0; wins=0; pnl_total=0.0
    warmup=120
    for i in range(warmup, len(closes)):
        window={"opens":opens[:i+1],"highs":highs[:i+1],"lows":lows[:i+1],"closes":closes[:i+1],"volumes":volumes[:i+1]}
        d=engine.evaluate(window,"1h")
        sig_dir="none"
        if use_signal_engine:
            sc=signal_candles_from_series({**window,"timestamps":times[:i+1]})
            if sc is not None:
                r=sig_engine.evaluate(sc)
                sig_dir=r.direction
        if open_qty>0:
            hit_sl = stop>0 and lows[i]<=stop
            hit_tp = tp>0 and highs[i]>=tp
            sig_flip_exit = use_signal_engine and sig_dir=="short" and (closes[i]*open_qty - entry_cost)>0
            if hit_sl or hit_tp or d.action=="SELL" or sig_flip_exit:
                exit_price = stop if hit_sl else (tp if hit_tp else closes[i])
                notional = open_qty*exit_price
                pnl = notional - entry_cost
                cash += notional*0.999
                pnl_total += pnl
                completed+=1
                if pnl>0: wins+=1
                open_qty=0; entry_cost=0; stop=0; tp=0
        if open_qty<=0 and d.action=="BUY":
            if use_signal_engine and sig_dir=="short":
                pass
            else:
                alloc=min(100.0, cash)
                if alloc>=10:
                    open_qty=alloc/closes[i]
                    entry_cost=alloc
                    stop=closes[i]*0.99
                    tp=closes[i]*1.01
                    cash -= alloc
    winrate = (wins/completed*100) if completed else 0
    return {"trades":completed,"wins":wins,"winrate":round(winrate,1),"pnl":round(pnl_total,2),"cash":round(cash,2)}

for flag in (False,True):
    r=replay(flag)
    print(f"use_signal_engine={flag} trades={r['trades']} wins={r['wins']} winrate={r['winrate']} pnl={r['pnl']} cash={r['cash']}")
