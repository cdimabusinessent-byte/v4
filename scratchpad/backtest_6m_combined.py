import json, sys
from pathlib import Path
from collections import Counter
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.domain.strategy.engine import StrategyEngine

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
payload = json.loads(DATA.read_text())
bars = payload["bars"]
closes = [float(b[4]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
opens = [float(b[1]) for b in bars]
volumes = [float(b[5]) for b in bars]
times = [b[0] for b in bars]
data = {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes}

settings = Settings(news_sentiment_bias="-0.6")
engine = StrategyEngine(settings)
engine.apply_governance([c["name"] for c in engine.strategy_catalog()])

WARMUP = 60
COST = 8e-4
trades = []
open_entry = None
equity = 1.0
peak = 1.0
maxdd = 0.0
regs = Counter()
acts = Counter()

for i in range(WARMUP, len(closes)):
    window = {k: v[:i+1] for k, v in data.items()}
    dec = engine.evaluate(window, "1h", spread_pct=0.0)
    price = closes[i]
    regs[dec.regime] += 1
    acts[dec.action] += 1
    if open_entry is not None:
        ei, ep, sl, tp = open_entry
        hit_sl = sl is not None and lows[i] <= sl
        hit_tp = tp is not None and highs[i] >= tp
        if hit_sl or hit_tp:
            exit_px = sl if (hit_sl and not hit_tp) or (hit_sl and hit_tp) else tp
            if exit_px is None: exit_px = price
            net = (exit_px - ep)/ep - COST
            trades.append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": exit_px, "net": net, "type": "SL" if hit_sl else "TP"})
            equity *= (1+net)
            peak = max(peak, equity)
            maxdd = max(maxdd, (peak-equity)/peak)
            open_entry = None
    if open_entry is None and dec.action == "BUY":
        open_entry = (i, price, dec.stop_loss, dec.take_profit)
    elif open_entry is not None and dec.action == "SELL":
        ei, ep, sl, tp = open_entry
        net = (price - ep)/ep - COST
        trades.append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": price, "net": net, "type": "signal"})
        equity *= (1+net)
        peak = max(peak, equity)
        maxdd = max(maxdd, (peak-equity)/peak)
        open_entry = None

if open_entry is not None:
    ei, ep, sl, tp = open_entry
    price = closes[-1]
    net = (price - ep)/ep - COST
    trades.append({"entry_i": ei, "exit_i": len(closes)-1, "entry": ep, "exit": price, "net": net, "type": "EOD"})
    equity *= (1+net)
    peak = max(peak, equity)
    maxdd = max(maxdd, (peak-equity)/peak)

n = len(trades)
wins = [t for t in trades if t["net"]>0]
print(f"Combined engine (quorum) on 6m EURUSDz H1: trades={n} winrate={len(wins)/n if n else 0:.1%} "
      f"total_ret={equity-1:.2%} maxdd={maxdd:.2%} expectancy={(sum(t['net'] for t in trades)/n if n else 0):.3%}")
print("trade types:", {t: sum(1 for x in trades if x['type']==t) for t in set(x['type'] for x in trades)})
print("regimes:", dict(regs))
print("actions:", dict(acts))
